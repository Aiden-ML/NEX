"""Review, concurrency, immutable contents and identity govern actual saved files."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.persistence.personal_space import PersonalSpaceStore
from agentic_rag.persistence.workspace import WorkspaceStore
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.mcp_services import McpConnectionError
from agentic_rag.runtime.personal_space_tools import personal_space_tools
from agentic_rag.runtime.write_operations import WriteOperations


class WriteOperationTests(unittest.IsolatedAsyncioTestCase):
    async def test_unicode_text_uses_actual_utf8_bytes_within_the_documented_character_limit(
        self,
    ):
        content = "中" * 64000
        saved = await self.request("auto_write", content=content)
        self.assertEqual("succeeded", saved["status"])
        self.assertEqual(
            content.encode("utf-8"),
            self.space.read_file(self.owner, saved["result"]["storage_id"])[2],
        )
        rejected = await self.request(
            "auto_write",
            name="too-long.txt",
            revision=saved["result"]["revision"],
            content=content + "中",
        )
        self.assertEqual("failed", rejected["status"])
        self.assertEqual(
            1,
            self.db.fetch_one("SELECT COUNT(*) total FROM personal_space_files")[
                "total"
            ],
        )

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app(
            AppSettings(
                database_path=str(Path(folder.name) / "operations.db"),
                auth_mode="header",
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        self.db = self.app.state.platform.database
        self.addCleanup(self.db.close)
        self.workspace = WorkspaceStore(self.db)
        self.space = PersonalSpaceStore(self.db)
        self.owner = Principal("one", "alice")
        self.chat = self.workspace.create(
            self.owner, "chat", {"title": "Review writes"}
        )
        self.operations = WriteOperations(self.db, self.workspace, self.space)
        self.arguments = {
            "name": "review.md",
            "content": "# Actual file\nWRITE1201",
            "parent_id": None,
            "replace_entry_id": None,
            "revision": 0,
        }

    async def request(self, permission="confirm_write", *, run_id=None, **changes):
        return await self.operations.submit(
            self.owner,
            self.chat.id,
            run_id or uuid4().hex,
            "personal_text",
            {**self.arguments, **changes},
            permission,
        )

    async def test_same_effect_in_one_run_is_not_repeated_even_after_success_or_unknown_mcp_result(
        self,
    ):
        pending = await self.request(run_id="same-turn")
        duplicate = await self.request(run_id="same-turn", revision=99)
        self.assertEqual(pending["id"], duplicate["id"])
        saved = await self.operations.decide(
            self.owner, self.chat.id, pending["id"], True
        )
        retried = await self.request(
            "auto_write", run_id="same-turn", revision=saved["result"]["revision"]
        )
        self.assertEqual(saved["id"], retried["id"])
        self.assertEqual(
            1,
            self.db.fetch_one("SELECT COUNT(*) total FROM personal_space_files")[
                "total"
            ],
        )
        self.operations.mcp = AsyncMock()
        self.operations.mcp.invoke.side_effect = McpConnectionError(
            "Action may have executed, but access changed before receipt"
        )
        arguments = {
            "service_id": "fixture",
            "tool_name": "write",
            "arguments": {"text": "once"},
            "revision": 1,
        }
        unknown = await self.operations.submit(
            self.owner,
            self.chat.id,
            "same-mcp-turn",
            "mcp_call",
            arguments,
            "auto_write",
        )
        self.assertEqual("unknown", unknown["status"])
        duplicate = await self.operations.submit(
            self.owner,
            self.chat.id,
            "same-mcp-turn",
            "mcp_call",
            {**arguments, "revision": 2},
            "auto_write",
        )
        self.assertEqual(unknown["id"], duplicate["id"])
        self.operations.mcp.invoke.assert_awaited_once()

    async def test_read_only_rejection_and_pending_review_have_no_file_side_effect(
        self,
    ):
        with self.assertRaises(PermissionError):
            await self.request("read_only")
        self.assertEqual([], self.operations.list(self.owner, self.chat.id))
        pending = await self.request()
        self.assertEqual("pending", pending["status"])
        self.assertEqual([], self.space.snapshot(self.owner)["entries"])
        rejected = await self.operations.decide(
            self.owner, self.chat.id, pending["id"], False
        )
        self.assertEqual("rejected", rejected["status"])
        again = await self.operations.decide(
            self.owner, self.chat.id, pending["id"], True
        )
        self.assertEqual("rejected", again["status"])
        functions = {
            tool.__name__: tool
            for tool in personal_space_tools(
                self.operations,
                self.owner,
                self.chat.id,
                "read-receipt",
                "read_only",
                lambda item: None,
            )(lambda trace: None)
        }
        receipt = await functions["write_operation_status"](pending["id"])
        self.assertEqual("rejected", receipt["result"]["status"])
        self.assertEqual(pending["id"], receipt["evidence"][0]["id"])
        self.assertIn('"result": null', receipt["evidence"][0]["content"])
        self.assertEqual(
            0,
            self.db.fetch_one("SELECT COUNT(*) total FROM personal_space_files")[
                "total"
            ],
        )

    async def test_concurrent_approval_executes_once_and_updates_preserve_old_original(
        self,
    ):
        pending = await self.request()
        await asyncio.gather(
            *(
                self.operations.decide(self.owner, self.chat.id, pending["id"], True)
                for _ in range(3)
            )
        )
        receipt = self.operations.get(self.owner, self.chat.id, pending["id"])
        self.assertEqual("succeeded", receipt["status"])
        first = receipt["result"]
        self.assertEqual(
            self.arguments["content"].encode(),
            self.space.read_file(self.owner, first["storage_id"])[2],
        )
        self.assertEqual(
            1,
            self.db.fetch_one("SELECT COUNT(*) total FROM personal_space_files")[
                "total"
            ],
        )
        newer = await self.request(
            "auto_write",
            revision=first["revision"],
            replace_entry_id=first["entry_id"],
            content="Edited content",
        )
        self.assertEqual("succeeded", newer["status"])
        self.assertEqual(first["entry_id"], newer["result"]["entry_id"])
        self.assertEqual(
            b"Edited content",
            self.space.read_file(self.owner, newer["result"]["storage_id"])[2],
        )
        self.assertEqual(
            self.arguments["content"].encode(),
            self.space.read_file(self.owner, first["storage_id"])[2],
        )
        self.assertEqual(1, len(self.space.snapshot(self.owner)["entries"]))

    async def test_stale_directory_or_name_collision_cannot_leave_hidden_or_overwritten_original(
        self,
    ):
        pending = await self.request()
        self.space.replace_catalogue(self.owner, 0, [])
        failed = await self.operations.decide(
            self.owner, self.chat.id, pending["id"], True
        )
        self.assertEqual("failed", failed["status"])
        self.assertEqual(
            0,
            self.db.fetch_one("SELECT COUNT(*) total FROM personal_space_files")[
                "total"
            ],
        )
        first = await self.request("auto_write", revision=1)
        duplicate = await self.request(
            "auto_write", revision=first["result"]["revision"]
        )
        self.assertEqual("failed", duplicate["status"])
        self.assertEqual(
            1,
            self.db.fetch_one("SELECT COUNT(*) total FROM personal_space_files")[
                "total"
            ],
        )

    async def test_http_decision_is_scoped_and_cannot_replace_reviewed_arguments(self):
        pending = await self.request()
        path = f"/v1/workspace/chats/{self.chat.id}/operations/{pending['id']}/decision"
        headers = {"X-Tenant-ID": "one", "X-User-ID": "alice"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        ) as client:
            for scope in (
                {**headers, "X-User-ID": "bob"},
                {**headers, "X-Tenant-ID": "two"},
            ):
                self.assertEqual(
                    404,
                    (
                        await client.post(path, headers=scope, json={"approve": True})
                    ).status_code,
                )
            self.assertEqual(
                422,
                (
                    await client.post(
                        path,
                        headers=headers,
                        json={"approve": True, "arguments": {"content": "tampered"}},
                    )
                ).status_code,
            )
            self.assertEqual(
                422,
                (
                    await client.post(path, headers=headers, json={"approve": "true"})
                ).status_code,
            )
            saved = await client.post(path, headers=headers, json={"approve": True})
            self.assertEqual(200, saved.status_code, saved.text)
            self.assertEqual("succeeded", saved.json()["status"])
            file_id = saved.json()["result"]["storage_id"]
            self.assertEqual(
                self.arguments["content"].encode(),
                self.space.read_file(self.owner, file_id)[2],
            )

    async def test_expired_pending_and_interrupted_external_calls_are_never_replayed(
        self,
    ):
        pending = await self.request()
        self.db.execute(
            "UPDATE workspace_write_operations SET expires_at=0 WHERE id=?",
            (pending["id"],),
        )
        expired = await self.operations.decide(
            self.owner, self.chat.id, pending["id"], True
        )
        self.assertEqual("expired", expired["status"])
        mcp = AsyncMock()
        mcp.invoke.side_effect = TimeoutError(
            "Lost the provider response after sending"
        )
        self.operations.mcp = mcp
        operation = await self.operations.submit(
            self.owner,
            self.chat.id,
            "test-run",
            "mcp_call",
            {
                "service_id": "fixture",
                "tool_name": "write",
                "arguments": {"text": "test"},
                "revision": 2,
            },
            "confirm_write",
        )
        with self.assertRaises(TimeoutError):
            await self.operations.decide(
                self.owner, self.chat.id, operation["id"], True
            )
        unknown = await self.operations.decide(
            self.owner, self.chat.id, operation["id"], True
        )
        self.assertEqual("unknown", unknown["status"])
        mcp.invoke.assert_awaited_once_with(
            self.owner,
            "fixture",
            "write",
            {"text": "test"},
            allow_write=True,
            expected_revision=2,
        )

    async def test_personal_tools_read_only_gate_and_real_snapshot_use_owned_active_entries(
        self,
    ):
        evidence, traces = [], []
        tools = personal_space_tools(
            self.operations,
            self.owner,
            self.chat.id,
            "run",
            "read_only",
            evidence.append,
        )(traces.append)
        functions = {tool.__name__: tool for tool in tools}
        denied = await functions["write_personal_file"](
            "forbidden.txt", "must not save"
        )
        self.assertEqual("error", denied["status"])
        self.assertEqual([], self.operations.list(self.owner, self.chat.id))
        saved = await self.request("auto_write")
        loaded = await functions["read_personal_file"](saved["result"]["entry_id"])
        self.assertEqual("success", loaded["status"])
        self.assertIn("WRITE1201", loaded["evidence"][0]["content"])
        foreign = personal_space_tools(
            self.operations,
            Principal("one", "bob"),
            "irrelevant",
            "run",
            "auto_write",
            lambda item: None,
        )(lambda trace: None)
        reader = next(tool for tool in foreign if tool.__name__ == "read_personal_file")
        self.assertEqual("error", (await reader(saved["result"]["entry_id"]))["status"])
