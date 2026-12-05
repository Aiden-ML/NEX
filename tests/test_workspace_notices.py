"""Reminder dispatch, completion cancellation and durable personal acknowledgement."""

import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from agentic_rag.api.workspace import TodoInput
from agentic_rag.contracts import Principal
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.persistence.workspace import WorkspaceStore
from agentic_rag.runtime.workspace_notices import WorkspaceNotices


class WorkspaceNoticesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = SQLiteDatabase(Path(self.temp.name) / "reminders.db")
        self.store = WorkspaceStore(self.db)
        self.notices = WorkspaceNotices(self.db)
        self.owner = Principal("one", "alice")

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_due_is_dispatched_once_and_receipt_is_private_and_durable(self):
        record = self.store.create(
            self.owner,
            "todo",
            {"title": "Fixture", "notes": "real stored notes", "completed": False},
            next_due=200,
        )
        self.assertEqual(0, self.notices.dispatch_due(199))
        self.assertEqual(1, self.notices.dispatch_due(200))
        self.assertEqual(0, self.notices.dispatch_due(300))
        self.assertIsNone(self.store.get(self.owner, "todo", record.id).next_due)
        notice = self.notices.list(self.owner)[0]
        self.assertEqual("real stored notes", notice["content"])
        self.assertEqual(f"/calendar?todo={record.id}", notice["href"])
        self.assertIsNone(notice["read_at"])
        # Historical bare-calendar links resolve to their original todo without rewriting the receipt.
        self.db.execute(
            "UPDATE workspace_notices SET href='/calendar' WHERE id=?", (notice["id"],)
        )
        self.assertEqual(
            f"/calendar?todo={record.id}", self.notices.list(self.owner)[0]["href"]
        )
        for foreign in (Principal("one", "bob"), Principal("two", "alice")):
            self.assertEqual([], self.notices.list(foreign))
            with self.assertRaises(KeyError):
                self.notices.read(foreign, notice["id"])
        self.notices.read(self.owner, notice["id"])
        reopened = WorkspaceNotices(self.db)
        self.assertIsNotNone(reopened.list(self.owner)[0]["read_at"])

    def test_completion_cancels_and_time_edit_moves_the_actual_dispatch(self):
        first = self.store.create(
            self.owner, "todo", {"title": "Complete", "completed": False}, next_due=100
        )
        self.store.update(
            self.owner, "todo", first.id, {"completed": True}, next_due=None
        )
        second = self.store.create(
            self.owner, "todo", {"title": "Moved", "completed": False}, next_due=100
        )
        self.store.update(self.owner, "todo", second.id, {}, next_due=300)
        self.assertEqual(0, self.notices.dispatch_due(200))
        self.assertEqual(1, self.notices.dispatch_due(300))
        self.assertEqual(
            ["待办提醒：Moved"],
            [notice["title"] for notice in self.notices.list(self.owner)],
        )

    def test_invalid_calendar_spans_and_late_reminders_are_rejected(self):
        for fields in (
            {"starts_at": 200},
            {"starts_at": 200, "ends_at": 100},
            {"starts_at": 200, "ends_at": 300, "remind_at": 201},
            {"starts_at": float("nan"), "ends_at": 300},
        ):
            with self.assertRaises(ValidationError):
                TodoInput(title="Fixture", **fields)
        self.assertIsNone(TodoInput(title="An undated todo").remind_at)
