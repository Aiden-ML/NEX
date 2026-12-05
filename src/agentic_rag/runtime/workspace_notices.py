"""Persistent personal notifications and independently dispatched calendar reminders."""

import asyncio
import json
import logging
from time import time
from urllib.parse import quote
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from agentic_rag.contracts import Principal

LOGGER = logging.getLogger(__name__)


class WorkspaceNotices:
    """Retain personal receipts; dispatch due todos even without an open browser.

    Delivery means an in-app receipt, not email, OS push or guaranteed delivery
    to a closed browser. Receipts remain on the server until acknowledged.
    """

    def __init__(self, database) -> None:
        self.db = database
        database.execute("""CREATE TABLE IF NOT EXISTS workspace_notices (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, user_id TEXT NOT NULL,
            kind TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
            href TEXT NOT NULL, dedup_key TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
            read_at DOUBLE PRECISION, UNIQUE(tenant_id,user_id,dedup_key))""")
        database.execute("""CREATE INDEX IF NOT EXISTS workspace_notice_owner
            ON workspace_notices(tenant_id,user_id,created_at,id)""")

    def notify(
        self,
        principal: Principal,
        *,
        kind: str,
        title: str,
        content: str,
        href: str,
        dedup_key: str,
    ) -> None:
        """Insert once per recipient/key, preserving read state on retries."""
        self.db.execute(
            """INSERT INTO workspace_notices
               (id,tenant_id,user_id,kind,title,content,href,dedup_key,created_at)
               VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(tenant_id,user_id,dedup_key) DO NOTHING""",
            (
                f"notice_{uuid4().hex}",
                principal.tenant_id,
                principal.user_id,
                kind,
                title[:160],
                content[:1000],
                href,
                dedup_key,
                time(),
            ),
        )

    def list(self, principal: Principal) -> list[dict]:
        """Return the newest 200 personal receipts without other users' counts."""
        records = self.db.fetch_all(
            """SELECT id,kind,title,content,href,created_at,read_at,dedup_key FROM workspace_notices
               WHERE tenant_id=? AND user_id=? ORDER BY created_at DESC,id DESC LIMIT 200""",
            (principal.tenant_id, principal.user_id),
        )
        results = []
        for row in records:
            notice = dict(row)
            key = notice.pop("dedup_key")
            if notice["kind"] == "calendar" and key.startswith("todo:"):
                notice["href"] = f"/calendar?todo={quote(key.split(':')[1], safe='')}"
            results.append(notice)
        return results

    def read(self, principal: Principal, notice_id: str | None = None) -> None:
        """Mark one owned notice or all owned notices read; foreign IDs are missing."""
        if notice_id:
            self.db.fetch_one(
                "SELECT id FROM workspace_notices WHERE tenant_id=? AND user_id=? AND id=?",
                (principal.tenant_id, principal.user_id, notice_id),
            )
        self.db.execute(
            """UPDATE workspace_notices SET read_at=? WHERE tenant_id=? AND user_id=?
               AND read_at IS NULL"""
            + (" AND id=?" if notice_id else ""),
            (
                time(),
                principal.tenant_id,
                principal.user_id,
                *((notice_id,) if notice_id else ()),
            ),
        )

    def dispatch_due(self, now: float | None = None) -> int:
        """Emit current due reminders once, rechecking edits and completion atomically."""
        now = time() if now is None else now
        candidates = self.db.fetch_all(
            "SELECT id,tenant_id FROM workspace_records WHERE kind='todo' AND next_due<=? ORDER BY next_due LIMIT 100",
            (now,),
        )
        count = 0
        for candidate in candidates:
            with self.db.document_transaction(
                candidate["tenant_id"], f"workspace:{candidate['id']}"
            ):
                rows = self.db.fetch_all(
                    "SELECT * FROM workspace_records WHERE id=? AND kind='todo' AND next_due<=?",
                    (candidate["id"], now),
                )
                if not rows:
                    continue
                row = rows[0]
                payload = json.loads(row["payload"])
                if not payload.get("completed"):
                    self.notify(
                        Principal(row["tenant_id"], row["owner_id"]),
                        kind="calendar",
                        title=f"待办提醒：{payload['title']}",
                        content=payload.get("notes") or "日历待办已到提醒时间。",
                        href=f"/calendar?todo={quote(row['id'], safe='')}",
                        dedup_key=f"todo:{row['id']}:{row['next_due']}",
                    )
                    count += 1
                self.db.execute(
                    "UPDATE workspace_records SET next_due=NULL WHERE id=?",
                    (row["id"],),
                )
        return count

    async def poll(self) -> None:
        """Dispatch reminders independently of browser requests."""
        while True:
            try:
                await run_in_threadpool(self.dispatch_due)
            except Exception:
                LOGGER.exception("Calendar reminder dispatch failed")
            await asyncio.sleep(2)
