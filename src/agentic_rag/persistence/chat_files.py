"""Conversation-scoped original attachments and cleaned reference text."""

from dataclasses import dataclass
from time import time
from uuid import uuid4

from agentic_rag.contracts import Principal
from agentic_rag.persistence.postgres import PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.persistence.workspace import WorkspaceStore


@dataclass(frozen=True, slots=True)
class ChatFile:
    """Safe display metadata returned by uploads and list requests."""

    id: str
    name: str
    content_type: str
    size_bytes: int
    created_at: float


class ChatFiles:
    """Store bounded originals under the workspace chat's owner transaction."""

    def __init__(
        self, database: SQLiteDatabase | PostgresDatabase, workspace: WorkspaceStore
    ) -> None:
        self._db = database
        self._workspace = workspace

    def save(
        self,
        principal: Principal,
        chat_id: str,
        *,
        name: str,
        content_type: str,
        original: bytes,
        text: str,
    ) -> ChatFile:
        """Store an authorized attachment after parsing; at most 12 files per chat."""

        with self._workspace.transaction(principal, chat_id):
            self._workspace.get(principal, "chat", chat_id)
            count = self._db.fetch_one(
                "SELECT COUNT(*) AS total FROM workspace_chat_files WHERE chat_id=?",
                (chat_id,),
            )["total"]
            if count >= 12:
                raise ValueError("a chat can contain at most 12 attachments")
            item = ChatFile(
                uuid4().hex,
                name,
                content_type,
                len(original),
                self._workspace.chat_event_time(principal, chat_id, now=time()),
            )
            self._db.execute(
                """INSERT INTO workspace_chat_files
                   (id,chat_id,name,content_type,original,reference_text,size_bytes,created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    item.id,
                    chat_id,
                    name,
                    content_type,
                    original,
                    text,
                    item.size_bytes,
                    item.created_at,
                ),
            )
        return item

    def list_files(self, principal: Principal, chat_id: str) -> list[ChatFile]:
        """List only metadata for an owned conversation's attachments."""

        self._workspace.get(principal, "chat", chat_id)
        rows = self._db.fetch_all(
            """SELECT id,name,content_type,size_bytes,created_at FROM workspace_chat_files
               WHERE chat_id=? ORDER BY created_at,id""",
            (chat_id,),
        )
        return [ChatFile(**dict(row)) for row in rows]

    def read(
        self,
        principal: Principal,
        chat_id: str,
        file_id: str,
        *,
        original: bool,
    ) -> tuple[ChatFile, bytes | str]:
        """Read the original or cleaned text of one owned chat attachment."""

        self._workspace.get(principal, "chat", chat_id)
        body_column = "original" if original else "reference_text"
        row = dict(
            self._db.fetch_one(
                f"""SELECT id,name,content_type,size_bytes,created_at,{body_column}
                FROM workspace_chat_files WHERE chat_id=? AND id=?""",
                (chat_id, file_id),
            )
        )
        body = row.pop(body_column)
        return ChatFile(**row), body
