"""Durable, bounded synchronization of managed database views through existing intake."""

import asyncio
import logging
from time import time
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.http_collection import HttpCollectionError
from agentic_rag.data_platform.object_storage import ObjectStoreError
from agentic_rag.data_platform.postgres_collection import PostgresCollectionError

LOGGER = logging.getLogger(__name__)


class SourceSyncConflict(ValueError):
    """Reload a changed policy, or wait for its active collection to finish."""


class SourceSync:
    """Collect approved views without overlapping attempts or inventing publication.

    Policies run as the configuring administrator, rechecking source access on
    every attempt. Collection creates/reuses an intake job; it does not imply
    that processing or publishing completed. Expired leases become unknown,
    never replayed as the same attempt. Each next interval is a new capture.
    """

    def __init__(self, database, connections, collector, is_admin):
        self.db, self.connections, self.collector, self.is_admin = (
            database,
            connections,
            collector,
            is_admin,
        )
        for sql in (
            """CREATE TABLE IF NOT EXISTS source_sync_policies (
            tenant_id TEXT NOT NULL,source_id TEXT NOT NULL,actor_id TEXT NOT NULL,
            interval_seconds INTEGER NOT NULL,enabled INTEGER NOT NULL,revision INTEGER NOT NULL,
            next_due DOUBLE PRECISION,active_run TEXT,lease_until DOUBLE PRECISION,
            PRIMARY KEY(tenant_id,source_id))""",
            """CREATE TABLE IF NOT EXISTS source_sync_attempts (
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,source_id TEXT NOT NULL,
            actor_id TEXT NOT NULL,trigger_kind TEXT NOT NULL,status TEXT NOT NULL,
            started_at DOUBLE PRECISION NOT NULL,finished_at DOUBLE PRECISION,
            document_key TEXT,version INTEGER,job_id TEXT,error_code TEXT)""",
        ):
            database.execute(sql)

    def _require(self, principal, source_id):
        if not self.is_admin(principal):
            raise PermissionError("Source synchronization requires an administrator")
        self.connections.authorize_source(principal, source_id, AccessRole.MANAGER)

    def _row(self, principal, source_id):
        return self.db.fetch_one(
            "SELECT * FROM source_sync_policies WHERE tenant_id=? AND source_id=?",
            (principal.tenant_id, source_id),
        )

    def _recover(self, principal, source_id):
        """Retain interrupted outcomes and release an expired collection lease."""
        row = self._row(principal, source_id)
        if row["active_run"] and row["lease_until"] <= time():
            self.db.execute(
                "UPDATE source_sync_attempts SET status='unknown',error_code='interrupted',finished_at=? WHERE id=? AND status='running'",
                (time(), row["active_run"]),
            )
            self.db.execute(
                "UPDATE source_sync_policies SET active_run=NULL,lease_until=NULL WHERE tenant_id=? AND source_id=?",
                (principal.tenant_id, source_id),
            )

    def inspect(self, principal, source_id):
        """Return safe policy and recent attempt receipts, never connection secrets."""
        self._require(principal, source_id)
        with self.db.document_transaction(
            principal.tenant_id, "source-sync:" + source_id
        ):
            try:
                self._recover(principal, source_id)
                row = self._row(principal, source_id)
                policy = {
                    key: row[key]
                    for key in (
                        "actor_id",
                        "interval_seconds",
                        "revision",
                        "next_due",
                        "active_run",
                    )
                }
                policy["enabled"] = bool(row["enabled"])
            except KeyError:
                policy = None
        return {
            "policy": policy,
            "attempts": [
                dict(row)
                for row in self.db.fetch_all(
                    "SELECT id,actor_id,trigger_kind,status,started_at,finished_at,document_key,version,job_id,error_code FROM source_sync_attempts WHERE tenant_id=? AND source_id=? ORDER BY started_at DESC LIMIT 30",
                    (principal.tenant_id, source_id),
                )
            ],
        }

    def save(self, principal, source_id, interval_seconds, enabled, revision):
        """Save an opt-in interval with optimistic concurrency; saving never runs it."""
        self._require(principal, source_id)
        if not 60 <= interval_seconds <= 604800:
            raise ValueError("Sync interval must be between 60 and 604800 seconds")
        if self.connections.collection_binding(principal, source_id) is None:
            raise ValueError("Configure the database connection before synchronization")
        with self.db.document_transaction(
            principal.tenant_id, "source-sync:" + source_id
        ):
            try:
                self._recover(principal, source_id)
                previous = self._row(principal, source_id)
            except KeyError:
                previous = None
            if (previous["revision"] if previous else None) != revision:
                raise SourceSyncConflict("Sync policy changed; reload before saving")
            if previous and previous["active_run"]:
                raise SourceSyncConflict(
                    "Collection is running; wait before changing its policy"
                )
            self.db.execute(
                """INSERT INTO source_sync_policies
                (tenant_id,source_id,actor_id,interval_seconds,enabled,revision,next_due)
                VALUES (?,?,?,?,?,?,?) ON CONFLICT(tenant_id,source_id) DO UPDATE SET
                actor_id=excluded.actor_id,interval_seconds=excluded.interval_seconds,
                enabled=excluded.enabled,revision=excluded.revision,next_due=excluded.next_due""",
                (
                    principal.tenant_id,
                    source_id,
                    principal.user_id,
                    interval_seconds,
                    int(enabled),
                    (revision or 0) + 1,
                    time() + interval_seconds if enabled else None,
                ),
            )
        return self.inspect(principal, source_id)

    def _claim(self, principal, source_id, scheduled_due):
        self._require(principal, source_id)
        with self.db.document_transaction(
            principal.tenant_id, "source-sync:" + source_id
        ):
            self._recover(principal, source_id)
            policy = self._row(principal, source_id)
            if policy["active_run"]:
                raise SourceSyncConflict("This source already has a running collection")
            if scheduled_due is not None and (
                not policy["enabled"]
                or policy["next_due"] != scheduled_due
                or scheduled_due > time()
            ):
                return None
            identifier, started = "sync_" + uuid4().hex, time()
            self.db.execute(
                "INSERT INTO source_sync_attempts (id,tenant_id,source_id,actor_id,trigger_kind,status,started_at) VALUES (?,?,?,?,?,'running',?)",
                (
                    identifier,
                    principal.tenant_id,
                    source_id,
                    principal.user_id,
                    "scheduled" if scheduled_due is not None else "manual",
                    started,
                ),
            )
            self.db.execute(
                "UPDATE source_sync_policies SET active_run=?,lease_until=?,next_due=? WHERE tenant_id=? AND source_id=?",
                (
                    identifier,
                    started + 180,
                    started + policy["interval_seconds"] if policy["enabled"] else None,
                    principal.tenant_id,
                    source_id,
                ),
            )
            return identifier

    def _finish(
        self,
        principal,
        source_id,
        identifier,
        status,
        version=None,
        job=None,
        error=None,
    ):
        with self.db.document_transaction(
            principal.tenant_id, "source-sync:" + source_id
        ):
            self.db.execute(
                "UPDATE source_sync_attempts SET status=?,finished_at=?,document_key=?,version=?,job_id=?,error_code=? WHERE id=? AND status='running'",
                (
                    status,
                    time(),
                    version.document_key if version else None,
                    version.version if version else None,
                    job,
                    error,
                    identifier,
                ),
            )
            self.db.execute(
                "UPDATE source_sync_policies SET active_run=NULL,lease_until=NULL WHERE tenant_id=? AND source_id=? AND active_run=?",
                (principal.tenant_id, source_id, identifier),
            )

    async def execute(self, principal, source_id, *, scheduled_due=None):
        """Run one capture through the existing bounded, ACL-checked intake service."""
        identifier = await run_in_threadpool(
            self._claim, principal, source_id, scheduled_due
        )
        if identifier is None:
            return
        try:
            async with asyncio.timeout(120):
                version, job = await self.collector.collect(principal, source_id)
        except asyncio.CancelledError:
            await run_in_threadpool(
                self._finish,
                principal,
                source_id,
                identifier,
                "unknown",
                error="interrupted",
            )
            raise
        except (
            PermissionError,
            KeyError,
            ValueError,
            HttpCollectionError,
            PostgresCollectionError,
            ObjectStoreError,
        ) as failure:
            code = (
                "permission_denied"
                if isinstance(failure, PermissionError)
                else "collection_failed"
            )
            await run_in_threadpool(
                self._finish, principal, source_id, identifier, "failed", error=code
            )
        except Exception:  # noqa: BLE001 - retain uncertain outcomes without leaking provider errors
            await run_in_threadpool(
                self._finish,
                principal,
                source_id,
                identifier,
                "unknown",
                error="receipt_unavailable",
            )
        else:
            await run_in_threadpool(
                self._finish,
                principal,
                source_id,
                identifier,
                "collected",
                version,
                job,
            )

    async def poll_once(self):
        """Claim a bounded due batch without substituting a privileged system identity."""
        due = await run_in_threadpool(
            self.db.fetch_all,
            "SELECT tenant_id,source_id,actor_id,next_due FROM source_sync_policies WHERE enabled=1 AND next_due<=? AND (active_run IS NULL OR lease_until<=?) ORDER BY next_due LIMIT 8",
            (time(), time()),
        )
        for row in due:
            try:
                await self.execute(
                    Principal(row["tenant_id"], row["actor_id"]),
                    row["source_id"],
                    scheduled_due=row["next_due"],
                )
            except (PermissionError, KeyError):
                await run_in_threadpool(self._pause_denied, row)
            except SourceSyncConflict:
                LOGGER.info("Source sync claim was superseded")

    def _pause_denied(self, row):
        """Stop a now-unauthorized actor, leaving a safe receipt instead of a busy retry loop."""
        with self.db.document_transaction(
            row["tenant_id"], "source-sync:" + row["source_id"]
        ):
            current = self._row(
                Principal(row["tenant_id"], row["actor_id"]), row["source_id"]
            )
            if current["next_due"] != row["next_due"] or not current["enabled"]:
                return
            self.db.execute(
                "UPDATE source_sync_policies SET enabled=0,next_due=NULL,revision=revision+1 WHERE tenant_id=? AND source_id=?",
                (row["tenant_id"], row["source_id"]),
            )
            self.db.execute(
                "INSERT INTO source_sync_attempts (id,tenant_id,source_id,actor_id,trigger_kind,status,started_at,finished_at,error_code) VALUES (?,?,?,?,'scheduled','failed',?,?,'permission_denied')",
                (
                    "sync_" + uuid4().hex,
                    row["tenant_id"],
                    row["source_id"],
                    row["actor_id"],
                    time(),
                    time(),
                ),
            )

    async def poll(self):
        """Continue scheduling after isolated scan failures; cancellation still propagates."""
        while True:
            try:
                await self.poll_once()
            except Exception:
                LOGGER.exception("Source synchronization scan failed")
            await asyncio.sleep(2)
