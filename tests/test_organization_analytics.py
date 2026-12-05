"""Administrator analytics must aggregate actual observations within tenant/member scope."""

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentic_rag.contracts import Principal
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.persistence.workspace import WorkspaceStore
from agentic_rag.runtime.analytics import OrganizationAnalytics
from agentic_rag.runtime.usage import UsageMeter


class OrganizationAnalyticsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = SQLiteDatabase(Path(folder.name) / "analytics.db")
        self.addCleanup(self.db.close)
        self.workspace = WorkspaceStore(self.db)
        self.usage = UsageMeter(self.db)
        self.admin, self.alice = Principal("one", "admin"), Principal("one", "alice")
        profiles = SimpleNamespace(
            public_profiles=lambda _, user_id=None: [
                {"id": id, "name": id, "username": id, "position": "", "avatar": ""}
                for id in ("admin", "alice")
                if user_id == id or (user_id is None and id == "admin")
            ]
        )
        self.analytics = OrganizationAnalytics(
            self.db, lambda principal: principal.user_id == "admin", profiles
        )

    def test_known_tokens_and_partial_tool_outcomes_are_scoped_without_private_content(
        self,
    ):
        instant = datetime(2026, 12, 1, 1, tzinfo=UTC).timestamp()
        with (
            patch("agentic_rag.runtime.usage.time", return_value=instant),
            patch("agentic_rag.persistence.workspace.time", return_value=instant),
        ):
            self.usage.record(
                self.alice, "model-one", "actual-model", "endTurn", 100, 20
            )
            self.usage.record(
                self.admin, "model-two", "actual-model", "cancelled", None, None
            )
            self.usage.record(
                Principal("foreign", "alice"),
                "foreign",
                "secret-model",
                "endTurn",
                9999,
                9999,
            )
            chat = self.workspace.create(self.alice, "chat", {"title": "Private title"})
            run = self.workspace.reserve(
                self.alice, "chat", chat.id, "Private message", lease_seconds=10
            )
            self.workspace.finish(
                self.alice,
                "chat",
                chat.id,
                run,
                status="partial",
                result={
                    "response": {
                        "answer": "Private answer",
                        "trace": [
                            {
                                "tool_name": "web_search",
                                "status": "partial",
                                "latency_ms": 50,
                            },
                            {
                                "tool_name": "write_personal_file",
                                "status": "approval_required",
                            },
                            {"tool_name": "mcp_call", "status": "unknown"},
                        ],
                    }
                },
            )
        report = self.analytics.read(self.admin, now=instant + 1)
        self.assertEqual(
            (1, 2, 120, 1),
            (
                report["summary"]["messages"],
                report["summary"]["model_attempts"],
                report["summary"]["input_tokens"] + report["summary"]["output_tokens"],
                report["summary"]["unknown_usage"],
            ),
        )
        search = next(tool for tool in report["tools"] if tool["name"] == "web_search")
        self.assertEqual(
            (1, 1, 0),
            (
                search["calls"],
                search["partial"],
                search["failed"],
            ),
        )
        self.assertEqual(50, search["p95_ms"])
        unknown = next(tool for tool in report["tools"] if tool["name"] == "mcp_call")
        self.assertEqual((1, 0), (unknown["unknown"], unknown["failed"]))
        awaiting = next(
            tool for tool in report["tools"] if tool["name"] == "write_personal_file"
        )
        self.assertEqual((1, 0), (awaiting["pending"], awaiting["failed"]))
        self.assertNotIn("Private", str(report))
        self.assertNotIn("secret-model", str(report))
        filtered = self.analytics.read(self.admin, user_id="alice", now=instant + 1)
        self.assertEqual(1, filtered["summary"]["model_attempts"])
        self.assertEqual(["alice"], [item["id"] for item in filtered["members"]])
        with self.assertRaises(PermissionError):
            self.analytics.read(self.alice, now=instant + 1)
        with self.assertRaises(ValueError):
            self.analytics.read(self.admin, user_id="outsider", now=instant + 1)

    def test_empty_period_is_real_zero_with_no_invented_latency(self):
        report = self.analytics.read(self.admin)
        self.assertEqual(0, report["summary"]["messages"])
        self.assertEqual(0, report["summary"]["input_tokens"])
        self.assertIsNone(report["summary"]["p95_ms"])
        self.assertEqual([], report["tools"])
        self.assertEqual(30, len(report["daily"]))
