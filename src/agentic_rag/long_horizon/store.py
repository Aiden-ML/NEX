"""SQLite persistence for task memory and conversation-owned archive records."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from filelock import FileLock, Timeout

from agentic_rag.contracts import Principal
from agentic_rag.long_horizon.contracts import ArchiveEntry, ArchivePage, TaskMemory

_SCHEMA = """
CREATE TABLE IF NOT EXISTS long_tasks (
    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
    revision INTEGER NOT NULL, memory TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS long_archive (
    id TEXT PRIMARY KEY, task_id TEXT NOT NULL, kind TEXT NOT NULL,
    label TEXT NOT NULL, content TEXT NOT NULL, content_size INTEGER NOT NULL,
    FOREIGN KEY(task_id) REFERENCES long_tasks(id)
);
CREATE INDEX IF NOT EXISTS ix_long_archive_task ON long_archive(task_id);
"""
_ARCHIVE_LIMIT = 64 * 1024 * 1024
_RECORD_LIMIT = 2 * 1024 * 1024


class TaskConflict(ValueError):
    """Concurrent or stale modification of a conversation."""


class TaskArchiveError(ValueError):
    """A record could not be retained within the configured archive bounds."""


class TaskStore:
    """Persist private conversations and serialize mutations on one host."""

    def __init__(self, path: str) -> None:
        self._path = Path(path).expanduser().resolve()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._locks = self._path.with_name(self._path.name + ".locks")
        self._locks.mkdir(exist_ok=True)
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self._path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @contextmanager
    def lock(self, task_id: str) -> Iterator[None]:
        """Acquire the per-task lock or fail promptly if another window is active."""

        if len(task_id) != 32 or any(
            char not in "0123456789abcdef" for char in task_id
        ):
            raise KeyError(task_id)
        try:
            with FileLock(self._locks / f"{task_id}.lock", timeout=0):
                yield
        except Timeout as exc:
            raise TaskConflict("conversation is already running") from exc

    def create(self, principal: Principal, memory: TaskMemory) -> TaskMemory:
        """Store a new conversation using the authenticated owner's scope."""

        with self._connect() as connection:
            connection.execute(
                "INSERT INTO long_tasks VALUES (?, ?, ?, ?, ?)",
                (
                    memory.id,
                    principal.tenant_id,
                    principal.user_id,
                    0,
                    memory.model_dump_json(),
                ),
            )
        return memory

    def get(self, principal: Principal, task_id: str) -> TaskMemory:
        """Read an owned conversation, returning KeyError for absent or foreign IDs."""

        with self._connect() as connection:
            row = connection.execute(
                "SELECT memory FROM long_tasks WHERE id=? AND tenant=? AND owner=?",
                (task_id, principal.tenant_id, principal.user_id),
            ).fetchone()
        if row is None:
            raise KeyError(task_id)
        return TaskMemory.model_validate_json(row["memory"])

    def save(
        self, memory: TaskMemory, *, kind: str, label: str, text: str
    ) -> TaskMemory:
        """Atomically publish the next locked revision and its supporting record."""

        updated = memory.model_copy(update={"revision": memory.revision + 1})
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            entry = self._append(connection, memory.id, kind, label, text)
            if kind == "assistant":
                updated = updated.model_copy(update={"output_id": entry.id})
            cursor = connection.execute(
                "UPDATE long_tasks SET revision=?, memory=? WHERE id=? AND revision=?",
                (
                    updated.revision,
                    updated.model_dump_json(),
                    memory.id,
                    memory.revision,
                ),
            )
            if cursor.rowcount != 1:
                raise TaskConflict("conversation revision has changed")
        return updated

    def append(self, task_id: str, kind: str, label: str, text: str) -> ArchiveEntry:
        """Store exact captured text before issuing a reference to the model."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self._append(connection, task_id, kind, label, text)

    @staticmethod
    def _append(
        connection: sqlite3.Connection, task_id: str, kind: str, label: str, text: str
    ) -> ArchiveEntry:
        entry = ArchiveEntry(id=uuid4().hex, kind=kind, label=label)
        size = len(text.encode("utf-8"))
        if size > _RECORD_LIMIT:
            raise TaskArchiveError("archive record exceeds the size limit")
        used = connection.execute(
            "SELECT COALESCE(SUM(content_size), 0) FROM long_archive WHERE task_id=?",
            (task_id,),
        ).fetchone()[0]
        if used + size > _ARCHIVE_LIMIT:
            raise TaskArchiveError("conversation archive exceeds the size limit")
        connection.execute(
            "INSERT INTO long_archive VALUES (?, ?, ?, ?, ?, ?)",
            (entry.id, task_id, kind, label, text, size),
        )
        return entry

    def search(self, task_id: str, query: str) -> list[ArchiveEntry]:
        """Return at most ten references matching literal text within one conversation."""

        with self._connect() as connection:
            rows = connection.execute(
                """SELECT id, kind, label FROM long_archive WHERE task_id=?
                AND (instr(lower(label), lower(?)) > 0 OR instr(lower(content), lower(?)) > 0)
                ORDER BY rowid DESC LIMIT 10""",
                (task_id, query, query),
            ).fetchall()
        return [ArchiveEntry(**dict(row)) for row in rows]

    def read(self, task_id: str, entry_id: str, offset: int, limit: int) -> ArchivePage:
        """Read bounded Unicode characters by offset, rejecting foreign references."""

        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, kind, label, content FROM long_archive WHERE task_id=? AND id=?",
                (task_id, entry_id),
            ).fetchone()
        if row is None:
            raise KeyError(entry_id)
        text = row["content"][offset : offset + limit]
        next_offset = offset + len(text)
        return ArchivePage(
            entry=ArchiveEntry(id=row["id"], kind=row["kind"], label=row["label"]),
            text=text,
            next_offset=next_offset if next_offset < len(row["content"]) else None,
        )
