"""Branch snapshots preserve only the selected history without duplicating executions."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.persistence.chat_files import ChatFiles
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.persistence.workspace import WorkspaceBusy, WorkspaceStore
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class ChatBranchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "branches.db")
        self.app = create_app(
            AppSettings(database_path=self.path, auth_mode="header"),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        self.db = self.app.state.platform.database
        self.addCleanup(self.db.close)
        self.store = WorkspaceStore(self.db)
        self.files = ChatFiles(self.db, self.store)
        self.owner = Principal("one", "alice")
        self.chat = self.store.create(self.owner, "chat", {"title": "Original"})

    def turn(self, chat, message):
        run = self.store.reserve(self.owner, "chat", chat, message, lease_seconds=30)
        return self.store.finish(
            self.owner,
            "chat",
            chat,
            run,
            status="succeeded",
            result={
                "response": {"answer": "Answer " + message, "evidence": []},
                "warnings": [],
            },
            error_code=None,
        )

    def history(self, chat):
        return self.store.runs(self.owner, "chat", chat, offset=0, limit=100)

    async def test_cutoff_originals_and_independent_history_survive_source_deletion(
        self,
    ):
        self.files.save(
            self.owner,
            self.chat.id,
            name="first.txt",
            content_type="text/plain",
            original=b"first",
            text="first",
        )
        first = self.turn(self.chat.id, "FIRST")
        self.files.save(
            self.owner,
            self.chat.id,
            name="later.txt",
            content_type="text/plain",
            original=b"later",
            text="later",
        )
        self.turn(self.chat.id, "LATER")
        branch = self.store.branch_chat(self.owner, self.chat.id, first.id)
        inherited = self.history(branch.id)
        self.assertEqual(["FIRST"], [turn.message for turn in inherited])
        self.assertTrue(inherited[0].inherited)
        files = self.files.list_files(self.owner, branch.id)
        self.assertEqual(["first.txt"], [file.name for file in files])
        self.assertEqual(
            b"first",
            self.files.read(self.owner, branch.id, files[0].id, original=True)[1],
        )
        self.turn(branch.id, "BRANCH-ONLY")
        self.assertEqual(
            ["LATER", "FIRST"], [turn.message for turn in self.history(self.chat.id)]
        )
        # Inherited model/tool receipts must not increase real execution statistics.
        self.assertEqual(
            3, self.db.fetch_one("SELECT COUNT(*) total FROM workspace_runs")["total"]
        )
        self.store.delete(self.owner, "chat", self.chat.id)
        reopened = SQLiteDatabase(self.path)
        self.addCleanup(reopened.close)
        persisted = WorkspaceStore(reopened).runs(
            self.owner, "chat", branch.id, offset=0, limit=100
        )
        self.assertEqual(["BRANCH-ONLY", "FIRST"], [turn.message for turn in persisted])
        self.assertEqual([False, True], [turn.inherited for turn in persisted])

    async def test_foreign_or_unrelated_anchor_and_active_chat_cannot_create_partial_branch(
        self,
    ):
        first = self.turn(self.chat.id, "FIRST")
        other = self.store.create(self.owner, "chat", {"title": "Other"})
        unrelated = self.turn(other.id, "OTHER")
        for principal in (Principal("one", "bob"), Principal("two", "alice")):
            with self.assertRaises(KeyError):
                self.store.branch_chat(principal, self.chat.id, first.id)
        with self.assertRaises(KeyError):
            self.store.branch_chat(self.owner, self.chat.id, unrelated.id)
        active = self.store.reserve(
            self.owner, "chat", self.chat.id, "Running", lease_seconds=30
        )
        with self.assertRaises(WorkspaceBusy):
            self.store.branch_chat(self.owner, self.chat.id, first.id)
        self.assertEqual(
            2,
            self.db.fetch_one("SELECT COUNT(*) total FROM workspace_records")["total"],
        )
        self.assertIsNotNone(active)

    async def test_equal_or_backward_clock_preserves_branch_attachment_cutoff(self):
        """An upload after a reply cannot enter its branch on a tied/older clock."""
        for later_clock in (100.0, 90.0):
            with self.subTest(later_clock=later_clock):
                with (
                    patch("agentic_rag.persistence.workspace.time", return_value=100.0),
                    patch(
                        "agentic_rag.persistence.chat_files.time", return_value=100.0
                    ),
                ):
                    chat = self.store.create(self.owner, "chat", {"title": "Clock"})
                    self.files.save(
                        self.owner,
                        chat.id,
                        name="before.txt",
                        content_type="text/plain",
                        original=b"before",
                        text="before",
                    )
                    first = self.turn(chat.id, "FIRST")
                with (
                    patch(
                        "agentic_rag.persistence.workspace.time",
                        return_value=later_clock,
                    ),
                    patch(
                        "agentic_rag.persistence.chat_files.time",
                        return_value=later_clock,
                    ),
                ):
                    later = self.files.save(
                        self.owner,
                        chat.id,
                        name="after.txt",
                        content_type="text/plain",
                        original=b"after",
                        text="after",
                    )
                    second = self.turn(chat.id, "SECOND")
                    self.assertGreater(later.created_at, first.finished_at)
                    self.assertGreater(second.created_at, later.created_at)
                    first_branch = self.store.branch_chat(self.owner, chat.id, first.id)
                    second_branch = self.store.branch_chat(
                        self.owner, chat.id, second.id
                    )
                    nested = self.store.branch_chat(
                        self.owner, second_branch.id, first.id
                    )
                for branch in (first_branch, nested):
                    self.assertEqual(
                        ["before.txt"],
                        [
                            item.name
                            for item in self.files.list_files(self.owner, branch.id)
                        ],
                    )
                self.assertEqual(
                    ["before.txt", "after.txt"],
                    [
                        item.name
                        for item in self.files.list_files(self.owner, second_branch.id)
                    ],
                )
                self.assertEqual(
                    ["SECOND", "FIRST"],
                    [item.message for item in self.history(chat.id)],
                )

    async def test_authenticated_endpoint_and_nested_branch_preserve_lineage(self):
        first = self.turn(self.chat.id, "FIRST")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        ) as client:
            path = f"/v1/workspace/chats/{self.chat.id}/branches"
            headers = {"X-Tenant-ID": "one", "X-User-ID": "alice"}
            self.assertEqual(
                401,
                (
                    await client.post(path, json={"through_run_id": first.id})
                ).status_code,
            )
            response = await client.post(
                path, headers=headers, json={"through_run_id": first.id}
            )
            self.assertEqual(201, response.status_code, response.text)
            branch = response.json()
            self.assertEqual(self.chat.id, branch["payload"]["branch"]["chat_id"])
            continued = self.turn(branch["id"], "CONTINUED")
            nested = self.store.branch_chat(self.owner, branch["id"], continued.id)
            self.assertEqual(
                ["CONTINUED", "FIRST"],
                [turn.message for turn in self.history(nested.id)],
            )
            self.assertTrue(all(turn.inherited for turn in self.history(nested.id)))
            denied = await client.post(
                path,
                headers={**headers, "X-User-ID": "bob"},
                json={"through_run_id": first.id},
            )
            self.assertEqual(404, denied.status_code)
