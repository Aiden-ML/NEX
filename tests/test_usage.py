"""Observed consumption must remain scoped, idempotent and timezone-correct."""

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from agentic_rag.contracts import Principal
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.persistence.workspace import WorkspaceStore
from agentic_rag.runtime.usage import UsageMeter


class UsageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = SQLiteDatabase(Path(folder.name) / "usage.db")
        self.addCleanup(self.db.close)
        self.workspace = WorkspaceStore(self.db)
        self.meter = UsageMeter(self.db)
        self.owner = Principal("one", "alice")

    def test_receipts_do_not_double_count_or_turn_unknown_usage_into_zero(self):
        instant = datetime(2026, 11, 30, 16, 1, tzinfo=UTC).timestamp()
        with patch("agentic_rag.runtime.usage.time", return_value=instant):
            self.meter.record(self.owner, "root", "model", "success", 100, 20)
            self.meter.record(self.owner, "root", "model", "success", 100, 20)
            self.meter.record(self.owner, "child", "model", "success", 50, 10)
            self.meter.record(self.owner, "unknown", "model", "error", None, None)
            self.meter.record(
                Principal("one", "bob"), "peer", "model", "success", 99999, 99999
            )
            self.meter.record(
                Principal("two", "alice"), "foreign", "model", "success", 99999, 99999
            )
        local = self.meter.summary(self.owner, now=instant + 1)
        self.assertEqual("2026-12", local["month"])
        self.assertEqual(
            (3, 150, 30, 1),
            tuple(
                local[key]
                for key in (
                    "model_attempts",
                    "prompt_tokens",
                    "completion_tokens",
                    "unknown_usage",
                )
            ),
        )
        utc = self.meter.summary(self.owner, "UTC", now=instant + 1)
        self.assertEqual("2026-11", utc["month"])
        self.assertEqual(0, local["chats"])
        self.assertEqual(365, len(local["daily"]))
        self.assertNotIn("99999", str(local))

    def test_daily_activity_counts_real_chat_turns_and_respects_month_boundaries(self):
        old = datetime(2026, 11, 30, 15, 59, tzinfo=UTC).timestamp()
        fresh = old + 120
        with patch("agentic_rag.persistence.workspace.time", return_value=old):
            chat = self.workspace.create(self.owner, "chat", {"title": "Fixture"})
            self.workspace.reserve(
                self.owner, "chat", chat.id, "earlier", lease_seconds=180
            )
        with patch("agentic_rag.persistence.workspace.time", return_value=fresh):
            other = self.workspace.create(
                self.owner, "chat", {"title": "Second fixture"}
            )
            self.workspace.reserve(
                self.owner, "chat", other.id, "current", lease_seconds=180
            )
            self.workspace.create(
                Principal("one", "bob"), "chat", {"title": "Private peer"}
            )
        result = self.meter.summary(self.owner, now=fresh + 1)
        self.assertEqual(
            (1, 1, 1), (result["chats"], result["turns"], result["active_days"])
        )
        self.assertEqual(1, result["daily"]["2026-11-30"])
        self.assertEqual(1, result["daily"]["2026-12-01"])
        self.assertIsNone(result["metered_since"])
