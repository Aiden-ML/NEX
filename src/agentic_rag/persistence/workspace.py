"""Tenant-owned workspace records and durable execution history."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from math import inf, nextafter
from time import time
from typing import Any, Literal
from uuid import uuid4

from agentic_rag.contracts import Principal
from agentic_rag.persistence.postgres import PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase

WorkspaceKind = Literal["chat", "todo", "automation"]

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS workspace_records (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, owner_id TEXT NOT NULL,
        kind TEXT NOT NULL, payload TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
        updated_at DOUBLE PRECISION NOT NULL, next_due DOUBLE PRECISION,
        active_run TEXT, active_until DOUBLE PRECISION
    )""",
    """CREATE INDEX IF NOT EXISTS idx_workspace_owner
        ON workspace_records (tenant_id, owner_id, kind, updated_at, id)""",
    """CREATE INDEX IF NOT EXISTS idx_workspace_due
        ON workspace_records (kind, next_due)""",
    """CREATE TABLE IF NOT EXISTS workspace_runs (
        id TEXT PRIMARY KEY, record_id TEXT NOT NULL REFERENCES workspace_records(id) ON DELETE CASCADE,
        message TEXT NOT NULL, status TEXT NOT NULL, result TEXT,
        error_code TEXT, created_at DOUBLE PRECISION NOT NULL, finished_at DOUBLE PRECISION
    )""",
    """CREATE INDEX IF NOT EXISTS idx_workspace_runs
        ON workspace_runs (record_id, created_at, id)""",
    """CREATE TABLE IF NOT EXISTS workspace_cancellations (
        run_id TEXT PRIMARY KEY REFERENCES workspace_runs(id) ON DELETE CASCADE,
        requested_at DOUBLE PRECISION NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS workspace_chat_files (
        id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES workspace_records(id) ON DELETE CASCADE,
        name TEXT NOT NULL, content_type TEXT NOT NULL, original BYTEA NOT NULL,
        reference_text TEXT NOT NULL, size_bytes INTEGER NOT NULL, created_at DOUBLE PRECISION NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS idx_workspace_chat_files ON workspace_chat_files (chat_id)""",
    """CREATE TABLE IF NOT EXISTS workspace_branch_turns (
        record_id TEXT NOT NULL REFERENCES workspace_records(id) ON DELETE CASCADE,
        id TEXT NOT NULL, message TEXT NOT NULL, status TEXT NOT NULL, result TEXT,
        error_code TEXT, created_at DOUBLE PRECISION NOT NULL, finished_at DOUBLE PRECISION,
        PRIMARY KEY(record_id,id))""",
)


class WorkspaceBusy(ValueError):
    """A running request already holds the record's execution reservation."""


@dataclass(frozen=True, slots=True)
class WorkspaceRecord:
    """Stored definition and scheduling metadata, independent of its history."""

    id: str
    kind: WorkspaceKind
    payload: dict[str, Any]
    created_at: float
    updated_at: float
    next_due: float | None


@dataclass(frozen=True, slots=True)
class WorkspaceRun:
    """One persisted user turn or automation attempt with its observed outcome."""

    id: str
    message: str
    status: str
    result: dict[str, Any] | None
    error_code: str | None
    created_at: float
    finished_at: float | None
    inherited: bool = False


def _record(row) -> WorkspaceRecord:
    return WorkspaceRecord(
        row["id"],
        row["kind"],
        json.loads(row["payload"]),
        row["created_at"],
        row["updated_at"],
        row["next_due"],
    )


def _run(row) -> WorkspaceRun:
    return WorkspaceRun(
        row["id"],
        row["message"],
        row["status"],
        json.loads(row["result"]) if row["result"] else None,
        row["error_code"],
        row["created_at"],
        row["finished_at"],
        bool(dict(row).get("inherited", False)),
    )


class WorkspaceStore:
    """Use the configured SQLite or PostgreSQL database and its short transactions."""

    def __init__(self, database: SQLiteDatabase | PostgresDatabase) -> None:
        self._db = database
        with database.document_transaction("workspace-schema", "v1"):
            for statement in _SCHEMA:
                database.execute(statement)

    @staticmethod
    def _scope(principal: Principal) -> tuple[str, str]:
        return principal.tenant_id, principal.user_id

    def _owned(self, principal: Principal, kind: WorkspaceKind, record_id: str):
        return self._db.fetch_one(
            """SELECT * FROM workspace_records
               WHERE tenant_id=? AND owner_id=? AND kind=? AND id=?""",
            (*self._scope(principal), kind, record_id),
        )

    def transaction(self, principal: Principal, record_id: str):
        """Hold a short write lock for one workspace record and its dependents."""

        return self._db.document_transaction(
            principal.tenant_id, f"workspace:{record_id}"
        )

    def create(
        self,
        principal: Principal,
        kind: WorkspaceKind,
        payload: Mapping[str, Any],
        *,
        next_due: float | None = None,
    ) -> WorkspaceRecord:
        """Create an owned record; next_due is a UTC epoch when scheduled."""

        record_id, now = uuid4().hex, time()
        self._db.execute(
            """INSERT INTO workspace_records
               (id,tenant_id,owner_id,kind,payload,created_at,updated_at,next_due)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                record_id,
                *self._scope(principal),
                kind,
                json.dumps(dict(payload)),
                now,
                now,
                next_due,
            ),
        )
        return self.get(principal, kind, record_id)

    def get(
        self, principal: Principal, kind: WorkspaceKind, record_id: str
    ) -> WorkspaceRecord:
        """Read a record owned by this user; absent or foreign IDs raise KeyError."""

        return _record(self._owned(principal, kind, record_id))

    def list_records(
        self,
        principal: Principal,
        kind: WorkspaceKind,
        *,
        offset: int,
        limit: int,
    ) -> list[WorkspaceRecord]:
        """Page a user's records from most recently changed to oldest."""

        return [
            _record(row)
            for row in self._db.fetch_all(
                """SELECT * FROM workspace_records WHERE tenant_id=? AND owner_id=? AND kind=?
                   ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?""",
                (*self._scope(principal), kind, limit, offset),
            )
        ]

    def update(
        self,
        principal: Principal,
        kind: WorkspaceKind,
        record_id: str,
        values: Mapping[str, Any],
        *,
        next_due: float | None = None,
    ) -> WorkspaceRecord:
        """Patch the definition and update a schedule without racing an active run."""

        with self.transaction(principal, record_id):
            row = self._owned(principal, kind, record_id)
            now = time()
            self._clear_expired(row, now)
            payload = json.loads(row["payload"]) | dict(values)
            self._db.execute(
                "UPDATE workspace_records SET payload=?,updated_at=?,next_due=? WHERE id=?",
                (json.dumps(payload), now, next_due, record_id),
            )
            return self.get(principal, kind, record_id)

    def delete(self, principal: Principal, kind: WorkspaceKind, record_id: str) -> None:
        """Delete an owned idle record and its history."""

        with self.transaction(principal, record_id):
            self._clear_expired(self._owned(principal, kind, record_id), time())
            # Keep the contract independent of SQLite's per-connection FK pragma.
            if kind == "chat":
                self._db.execute(
                    "DELETE FROM workspace_chat_files WHERE chat_id=?", (record_id,)
                )
            self._db.execute(
                "DELETE FROM workspace_branch_turns WHERE record_id=?", (record_id,)
            )
            self._db.execute(
                "DELETE FROM workspace_runs WHERE record_id=?", (record_id,)
            )
            self._db.execute("DELETE FROM workspace_records WHERE id=?", (record_id,))

    def runs(
        self,
        principal: Principal,
        kind: WorkspaceKind,
        record_id: str,
        *,
        offset: int,
        limit: int,
    ) -> list[WorkspaceRun]:
        """Read history newest first; users can only read their own records."""

        self._owned(principal, kind, record_id)
        return [
            _run(row)
            for row in self._db.fetch_all(
                """SELECT id,message,status,result,error_code,created_at,finished_at,0 AS inherited
                   FROM workspace_runs WHERE record_id=?
                   UNION ALL
                   SELECT id,message,status,result,error_code,created_at,finished_at,1 AS inherited
                   FROM workspace_branch_turns WHERE record_id=?
                   ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""",
                (record_id, record_id, limit, offset),
            )
        ]

    def branch_chat(
        self, principal: Principal, chat_id: str, through_run_id: str
    ) -> WorkspaceRecord:
        """Snapshot owned history through one completed reply into an independent chat.

        Inherited receipts live separately so activity and usage do not count
        them as new executions. Copy attachment originals up to the fork time.
        Up to 1000 turns are supported; larger histories fail without creating
        a partial branch. Foreign IDs and anchors raise KeyError, active chats
        raise WorkspaceBusy. The entire snapshot is committed atomically.
        """
        with self.transaction(principal, chat_id):
            original = self._owned(principal, "chat", chat_id)
            self._clear_expired(original, time())
            turns = self.runs(principal, "chat", chat_id, offset=0, limit=1001)
            if len(turns) > 1000:
                raise ValueError("Branch history exceeds the supported 1000 turns")
            anchor = next(
                (
                    index
                    for index, turn in enumerate(turns)
                    if turn.id == through_run_id
                ),
                None,
            )
            if anchor is None:
                raise KeyError("Branch turn not found")
            inherited = turns[anchor:]
            branch = self.create(
                principal,
                "chat",
                {
                    "title": (json.loads(original["payload"])["title"] + " · 分支")[
                        :160
                    ],
                    "branch": {"chat_id": chat_id, "through_run_id": through_run_id},
                },
            )
            for turn in inherited:
                self._db.execute(
                    """INSERT INTO workspace_branch_turns
                       (record_id,id,message,status,result,error_code,created_at,finished_at)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        branch.id,
                        turn.id,
                        turn.message,
                        turn.status,
                        json.dumps(turn.result) if turn.result is not None else None,
                        turn.error_code,
                        turn.created_at,
                        turn.finished_at,
                    ),
                )
            for file in self._db.fetch_all(
                "SELECT * FROM workspace_chat_files WHERE chat_id=? AND created_at<=?",
                (chat_id, turns[anchor].finished_at or turns[anchor].created_at),
            ):
                self._db.execute(
                    """INSERT INTO workspace_chat_files
                       (id,chat_id,name,content_type,original,reference_text,size_bytes,created_at)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        uuid4().hex,
                        branch.id,
                        file["name"],
                        file["content_type"],
                        file["original"],
                        file["reference_text"],
                        file["size_bytes"],
                        file["created_at"],
                    ),
                )
            return branch

    def chat_event_time(
        self, principal: Principal, chat_id: str, *, now: float
    ) -> float:
        """Order chat events even when the wall clock repeats or moves backward.

        Call inside this chat's workspace transaction, before storing a turn or
        attachment. The timestamp exceeds every committed local/inherited event;
        this preserves branch cutoffs without relying on random ID ordering.
        Foreign chats raise KeyError. This method does not write state itself.
        """
        self._owned(principal, "chat", chat_id)
        latest = self._db.fetch_one(
            """SELECT MAX(event_time) AS last_event FROM (
               SELECT updated_at AS event_time FROM workspace_records WHERE id=?
               UNION ALL SELECT created_at FROM workspace_runs WHERE record_id=?
               UNION ALL SELECT finished_at FROM workspace_runs WHERE record_id=?
               UNION ALL SELECT created_at FROM workspace_branch_turns WHERE record_id=?
               UNION ALL SELECT finished_at FROM workspace_branch_turns WHERE record_id=?
               UNION ALL SELECT created_at FROM workspace_chat_files WHERE chat_id=?
               ) AS chat_events""",
            (chat_id,) * 6,
        )["last_event"]
        return max(now, nextafter(latest, inf))

    def reserve(
        self,
        principal: Principal,
        kind: WorkspaceKind,
        record_id: str,
        message: str,
        *,
        lease_seconds: float,
        schedule: WorkspaceRecord | None = None,
        next_due: float | None = None,
    ) -> str | None:
        """Record an attempt before inference; stale scheduler reads return None."""

        with self.transaction(principal, record_id):
            row = self._owned(principal, kind, record_id)
            now = time()
            if schedule is not None and (
                schedule.next_due is None
                or schedule.next_due > now
                or row["next_due"] != schedule.next_due
                or row["updated_at"] != schedule.updated_at
            ):
                return None
            self._clear_expired(row, now)
            if kind == "chat":
                now = self.chat_event_time(principal, record_id, now=now)
            run_id = uuid4().hex
            payload = row["payload"]
            if schedule is not None and next_due is None:
                payload = json.dumps(json.loads(payload) | {"enabled": False})
            self._db.execute(
                """INSERT INTO workspace_runs (id,record_id,message,status,created_at)
                   VALUES (?,?,?,'running',?)""",
                (run_id, record_id, message, now),
            )
            self._db.execute(
                """UPDATE workspace_records SET active_run=?,active_until=?,next_due=?,
                   updated_at=?,payload=? WHERE id=?""",
                (run_id, now + lease_seconds, next_due, now, payload, record_id),
            )
            return run_id

    def request_cancel(self, principal: Principal, chat_id: str) -> bool:
        """Request cancellation of this owner's current turn, including on another worker.

        Completed output and tool side effects are retained; cancellation does
        not roll back tools. The next turn starts after the lease is released.
        """
        with self.transaction(principal, chat_id):
            row = self._owned(principal, "chat", chat_id)
            if not row["active_run"]:
                return False
            self._db.execute(
                "INSERT INTO workspace_cancellations VALUES(?,?) ON CONFLICT(run_id) DO NOTHING",
                (row["active_run"], time()),
            )
            return True

    def cancellation_requested(self, run_id: str) -> bool:
        """Read a server-owned cancellation receipt; callers must already own its run."""
        return bool(
            self._db.fetch_all(
                "SELECT run_id FROM workspace_cancellations WHERE run_id=?", (run_id,)
            )
        )

    def finish(
        self,
        principal: Principal,
        kind: WorkspaceKind,
        record_id: str,
        run_id: str,
        *,
        status: str,
        result: dict[str, Any] | None,
        error_code: str | None = None,
    ) -> WorkspaceRun:
        """Publish completion only for the active reservation; reject stale writers."""

        with self.transaction(principal, record_id):
            row = self._owned(principal, kind, record_id)
            if row["active_run"] != run_id:
                raise WorkspaceBusy("execution reservation changed")
            now = time()
            if kind == "chat":
                now = self.chat_event_time(principal, record_id, now=now)
            self._db.execute(
                """UPDATE workspace_runs SET status=?,result=?,error_code=?,finished_at=?
                   WHERE id=?""",
                (
                    status,
                    json.dumps(result) if result is not None else None,
                    error_code,
                    now,
                    run_id,
                ),
            )
            self._db.execute(
                "UPDATE workspace_records SET active_run=NULL,active_until=NULL,updated_at=? WHERE id=?",
                (now, record_id),
            )
            return _run(
                self._db.fetch_one("SELECT * FROM workspace_runs WHERE id=?", (run_id,))
            )

    def due(
        self, *, now: float, limit: int = 16
    ) -> list[tuple[Principal, WorkspaceRecord]]:
        """Read due schedules, restoring interrupted attempts after their lease expires."""

        rows = self._db.fetch_all(
            """SELECT * FROM workspace_records
               WHERE (kind='automation' AND next_due<=?
                      AND (active_until IS NULL OR active_until<=?))
                   OR active_until<=?
               ORDER BY COALESCE(next_due,active_until), id LIMIT ?""",
            (now, now, now, limit),
        )
        return [
            (Principal(row["tenant_id"], row["owner_id"]), _record(row)) for row in rows
        ]

    def recover(self, principal: Principal, record: WorkspaceRecord) -> None:
        """Release an expired attempt without replaying a possibly executed action."""

        with self.transaction(principal, record.id):
            self._clear_expired(self._owned(principal, record.kind, record.id), time())

    def _clear_expired(self, row, now: float) -> None:
        if row["active_run"] is None:
            return
        if row["active_until"] > now:
            raise WorkspaceBusy("an execution is already running")
        self._db.execute(
            """UPDATE workspace_runs SET status='interrupted',error_code='lease_expired',
               finished_at=? WHERE id=?""",
            (now, row["active_run"]),
        )
        self._db.execute(
            "UPDATE workspace_records SET active_run=NULL,active_until=NULL WHERE id=?",
            (row["id"],),
        )
