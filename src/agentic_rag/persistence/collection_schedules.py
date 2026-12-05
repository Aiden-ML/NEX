"""Persist opt-in polling schedules on a dedicated PostgreSQL session."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from psycopg import Connection

    from agentic_rag.persistence.postgres import PostgresDatabase

_MAX_INTERVAL_SECONDS = 604_800
_MAX_DUE_LIMIT = 2_000
_SAFE_ERRORS = frozenset(
    {
        "permission_denied",
        "source_not_found",
        "source_not_configured",
        "original_store_unavailable",
        "intake_rejected",
        "source_timeout",
        "source_transport_failure",
        "source_conditional_unconfirmed",
        "source_content_type_mismatch",
        "source_encoding_unsupported",
        "source_length_invalid",
        "source_size_limit",
        "source_empty",
        "source_pagination_invalid_config",
        "source_pagination_snapshot_invalid",
        "source_pagination_snapshot_changed",
        "source_pagination_cursor_invalid",
        "source_pagination_cursor_repeated",
        "source_pagination_page_limit",
        "source_pagination_bundle_limit",
        "connection_failed",
        "query_failed",
        "query_timeout",
        "row_limit",
        "byte_limit",
        "character_limit",
        "unstable_order",
    }
    | {f"source_http_{status}" for status in range(300, 600)}
)

COLLECTION_SCHEDULE_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS collection_schedules (
    tenant_id TEXT NOT NULL, source_id TEXT NOT NULL, actor_id TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL CHECK (interval_seconds BETWEEN 1 AND {_MAX_INTERVAL_SECONDS}),
    enabled BOOLEAN NOT NULL, next_due_at TIMESTAMPTZ NOT NULL,
    last_error TEXT, last_job_id TEXT,
    PRIMARY KEY (tenant_id, source_id)
);
CREATE INDEX IF NOT EXISTS idx_collection_schedules_due
    ON collection_schedules (next_due_at, tenant_id, source_id) WHERE enabled;
"""


class CollectionScheduleBusy(RuntimeError):
    """An active poll or operator owns the schedule or its dedicated session."""


@dataclass(frozen=True, slots=True)
class CollectionSchedule:
    """The tenant, source, ordinary ACL actor, and cadence for one poll."""

    tenant_id: str
    source_id: str
    actor_id: str
    interval_seconds: int


@dataclass(frozen=True, slots=True)
class CollectionScheduleStatus(CollectionSchedule):
    """Private operator view, including the last accepted job and safe error."""

    enabled: bool
    next_due_at: datetime
    last_error: str | None
    last_job_id: str | None


class PostgresCollectionSchedules:
    """Store schedules and coordinate one active poll per dedicated database.

    Share this database with the claimed poll's intake and await all its work
    before releasing the claim. Schedule operations never reconnect. Across
    replicas, each uses its own session against the same platform database.
    """

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database
        self._active: tuple[CollectionSchedule, Connection[dict[str, Any]]] | None = (
            None
        )

    def set_schedule(
        self,
        tenant_id: str,
        source_id: str,
        actor_id: str,
        interval_seconds: int,
        *,
        enabled: bool = True,
    ) -> None:
        """Set a 1–604800 second cadence, due now when new or changed.

        Identical settings preserve timing and history. Changes clear the last
        error and preserve the last job. Raise CollectionScheduleBusy on contention.
        """
        _validate_id(actor_id)
        if (
            type(interval_seconds) is not int
            or not 1 <= interval_seconds <= _MAX_INTERVAL_SECONDS
        ):
            raise ValueError("Schedule interval is out of bounds")
        if type(enabled) is not bool:
            raise ValueError("Schedule enabled must be a boolean")
        with self._guard(tenant_id, source_id) as connection:
            if connection is None:
                raise CollectionScheduleBusy("Collection schedule is busy")
            connection.execute(
                """INSERT INTO collection_schedules
                   (tenant_id, source_id, actor_id, interval_seconds, enabled, next_due_at)
                   VALUES (%s, %s, %s, %s, %s, statement_timestamp())
                   ON CONFLICT (tenant_id, source_id) DO UPDATE SET
                       actor_id = EXCLUDED.actor_id,
                       interval_seconds = EXCLUDED.interval_seconds,
                       enabled = EXCLUDED.enabled, next_due_at = EXCLUDED.next_due_at,
                       last_error = NULL
                   WHERE collection_schedules.actor_id <> EXCLUDED.actor_id
                      OR collection_schedules.interval_seconds <> EXCLUDED.interval_seconds
                      OR collection_schedules.enabled <> EXCLUDED.enabled""",
                (tenant_id, source_id, actor_id, interval_seconds, enabled),
            )

    def pause_schedule(self, tenant_id: str, source_id: str) -> bool:
        """Return whether an enabled row was paused, preserving its history.

        Raise CollectionScheduleBusy while a poll or operator owns the schedule.
        """
        with self._guard(tenant_id, source_id) as connection:
            if connection is None:
                raise CollectionScheduleBusy("Collection schedule is busy")
            result = connection.execute(
                """UPDATE collection_schedules SET enabled = FALSE
                   WHERE tenant_id = %s AND source_id = %s AND enabled""",
                (tenant_id, source_id),
            )
            return result.rowcount == 1

    def get_schedule(
        self, tenant_id: str, source_id: str
    ) -> CollectionScheduleStatus | None:
        """Read one operator status, or None when missing. A pinned session is busy."""
        _validate_id(tenant_id)
        _validate_id(source_id)
        with self._database.pin_collection_session() as connection:
            if connection is None:
                raise CollectionScheduleBusy("Collection session is busy")
            row = connection.execute(
                """SELECT tenant_id, source_id, actor_id, interval_seconds, enabled,
                          next_due_at, last_error, last_job_id
                   FROM collection_schedules WHERE tenant_id = %s AND source_id = %s""",
                (tenant_id, source_id),
            ).fetchone()
        return CollectionScheduleStatus(**row) if row else None

    def list_due(self, *, limit: int) -> list[tuple[str, str]]:
        """Return up to 2000 due candidates by database time. A pinned session is busy."""
        if type(limit) is not int or not 1 <= limit <= _MAX_DUE_LIMIT:
            raise ValueError("Schedule scan limit is out of bounds")
        with self._database.pin_collection_session() as connection:
            if connection is None:
                raise CollectionScheduleBusy("Collection session is busy")
            rows = connection.execute(
                """SELECT tenant_id, source_id FROM collection_schedules
                   WHERE enabled AND next_due_at <= statement_timestamp()
                   ORDER BY next_due_at, tenant_id, source_id LIMIT %s""",
                (limit,),
            ).fetchall()
        return [(row["tenant_id"], row["source_id"]) for row in rows]

    @contextmanager
    def claim(
        self, tenant_id: str, source_id: str
    ) -> Iterator[CollectionSchedule | None]:
        """Yield one due schedule with its session pinned, or None if unavailable.

        Call complete with the yielded object to advance it. Exiting without
        completion leaves the row due for a later attempt.
        """
        with self._guard(tenant_id, source_id) as connection:
            row = None
            if connection is not None:
                row = connection.execute(
                    """SELECT tenant_id, source_id, actor_id, interval_seconds
                       FROM collection_schedules
                       WHERE tenant_id = %s AND source_id = %s AND enabled
                         AND next_due_at <= statement_timestamp()""",
                    (tenant_id, source_id),
                ).fetchone()
            if row is None:
                yield None
                return
            schedule = CollectionSchedule(**row)
            self._active = schedule, connection
            try:
                yield schedule
            finally:
                self._active = None

    def complete(
        self,
        schedule: CollectionSchedule,
        *,
        error: str | None = None,
        job_id: str | None = None,
    ) -> None:
        """Complete the active claim once and advance it from database time.

        Success records the supplied job and clears the error. Failure stores
        a fixed code, retains the previous job and retries in 5–60 seconds.
        A stale or already completed claim raises ValueError.
        """
        if self._active is None or self._active[0] is not schedule:
            raise ValueError("Schedule must be the active, uncompleted claim")
        connection = self._active[1]
        delay = schedule.interval_seconds
        if error is not None:
            error = error if error in _SAFE_ERRORS else "collection_failed"
            delay = min(60, max(5, delay))
            job_id = None
        elif job_id is not None:
            _validate_id(job_id)
        result = connection.execute(
            """UPDATE collection_schedules SET last_error = %s,
                   last_job_id = CASE WHEN %s THEN last_job_id ELSE %s END,
                   next_due_at = statement_timestamp() + make_interval(secs => %s)
               WHERE tenant_id = %s AND source_id = %s""",
            (
                error,
                error is not None,
                job_id,
                delay,
                schedule.tenant_id,
                schedule.source_id,
            ),
        )
        if result.rowcount != 1:
            raise RuntimeError("Claimed collection schedule no longer exists")
        self._active = None

    @contextmanager
    def _guard(
        self, tenant_id: str, source_id: str
    ) -> Iterator[Connection[dict[str, Any]] | None]:
        _validate_id(tenant_id)
        _validate_id(source_id)
        lock_key = _schedule_lock_key(tenant_id, source_id)
        with self._database.pin_collection_session() as connection:
            if connection is None or not _try_schedule_lock(connection, lock_key):
                yield None
                return
            body_failed = False
            try:
                yield connection
            except BaseException:
                body_failed = True
                raise
            finally:
                try:
                    row = connection.execute(
                        "SELECT pg_advisory_unlock(%s, %s) AS released", lock_key
                    ).fetchone()
                    if not row["released"]:
                        raise RuntimeError("Collection schedule lock was lost")
                except BaseException:
                    connection.close()
                    if not body_failed:
                        raise


def _try_schedule_lock(
    connection: Connection[dict[str, Any]], lock_key: tuple[int, int]
) -> bool:
    try:
        row = connection.execute(
            "SELECT pg_try_advisory_lock(%s, %s) AS acquired", lock_key
        ).fetchone()
        return row["acquired"]
    except BaseException:
        connection.close()
        raise


def _schedule_lock_key(tenant_id: str, source_id: str) -> tuple[int, int]:
    key = json.dumps(["collection-schedule-v1", tenant_id, source_id]).encode()
    digest = sha256(key).digest()
    return (
        int.from_bytes(digest[:4], "big", signed=True),
        int.from_bytes(digest[4:8], "big", signed=True),
    )


def _validate_id(value: str) -> None:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 256
        or not value.strip()
        or not value.isprintable()
    ):
        raise ValueError("Schedule identifiers must be printable and 1–256 characters")
