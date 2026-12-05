"""Source sync claims, restart persistence, permissions, receipts and interrupted attempts."""

import asyncio
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.source_sync import SourceSync, SourceSyncConflict


class SourceSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "sync.db"
        self.db = SQLiteDatabase(self.path)
        self.addCleanup(self.db.close)
        self.allowed = True
        self.configured = True
        self.connections = SimpleNamespace(
            authorize_source=self.authorize,
            collection_binding=lambda *args: object() if self.configured else None,
        )
        self.collector = SimpleNamespace(
            collect=AsyncMock(
                return_value=(
                    SimpleNamespace(document_key="fixture-key", version=2),
                    "fixture-job",
                )
            )
        )
        self.owner = Principal("org", "admin")
        self.service = self.make_service(self.db)

    def make_service(self, database):
        return SourceSync(
            database, self.connections, self.collector, lambda p: p.user_id == "admin"
        )

    def authorize(self, principal, source_id, role):
        if principal.tenant_id != "org" or source_id != "finance" or not self.allowed:
            raise PermissionError("No source access")

    def save(self, enabled=False, revision=None):
        return self.service.save(self.owner, "finance", 60, enabled, revision)

    async def test_schedule_reopens_claims_once_and_pause_stops_due_collection(self):
        self.save(True)
        self.db.execute("UPDATE source_sync_policies SET next_due=1")
        reopened = SQLiteDatabase(self.path)
        self.addCleanup(reopened.close)
        resumed = self.make_service(reopened)
        await asyncio.gather(resumed.poll_once(), self.service.poll_once())
        self.assertEqual(1, self.collector.collect.await_count)
        receipt = resumed.inspect(self.owner, "finance")
        self.assertEqual("scheduled", receipt["attempts"][0]["trigger_kind"])
        self.assertEqual("collected", receipt["attempts"][0]["status"])
        self.assertEqual("fixture-job", receipt["attempts"][0]["job_id"])
        self.assertEqual(2, receipt["attempts"][0]["version"])
        self.save(False, 1)
        await resumed.poll_once()
        self.assertEqual(1, self.collector.collect.await_count)
        self.assertIsNone(
            self.service.inspect(self.owner, "finance")["policy"]["next_due"]
        )

    async def test_active_capture_conflict_and_crash_never_replays_old_attempt(self):
        self.save()
        started, release = asyncio.Event(), asyncio.Event()

        async def capture(*args):
            started.set()
            await release.wait()
            return SimpleNamespace(document_key="real-key", version=1), "real-job"

        self.collector.collect.side_effect = capture
        task = asyncio.create_task(self.service.execute(self.owner, "finance"))
        await started.wait()
        try:
            with self.assertRaises(SourceSyncConflict):
                await self.service.execute(self.owner, "finance")
            with self.assertRaises(SourceSyncConflict):
                self.save(True, 1)
        finally:
            release.set()
            await task
        stale = self.service._claim(self.owner, "finance", None)
        self.db.execute("UPDATE source_sync_policies SET lease_until=1")
        receipt = self.service.inspect(self.owner, "finance")
        interrupted = next(item for item in receipt["attempts"] if item["id"] == stale)
        self.assertEqual("unknown", interrupted["status"])
        self.assertEqual("interrupted", interrupted["error_code"])
        self.assertEqual(1, self.collector.collect.await_count)

    async def test_current_permissions_config_cas_and_safe_failure(self):
        for caller in (Principal("org", "member"), Principal("elsewhere", "admin")):
            with self.assertRaises(PermissionError):
                self.service.inspect(caller, "finance")
            with self.assertRaises(PermissionError):
                self.service.save(caller, "finance", 60, True, None)
        self.configured = False
        with self.assertRaises(ValueError):
            self.save()
        self.configured = True
        self.save()
        with self.assertRaises(SourceSyncConflict):
            self.save(True)
        self.allowed = False
        with self.assertRaises(PermissionError):
            await self.service.execute(self.owner, "finance")
        self.assertEqual(0, self.collector.collect.await_count)
        self.allowed = True
        self.collector.collect.side_effect = ValueError("password=do-not-expose")
        await self.service.execute(self.owner, "finance")
        receipt = self.service.inspect(self.owner, "finance")
        self.assertEqual("failed", receipt["attempts"][0]["status"])
        self.assertEqual("collection_failed", receipt["attempts"][0]["error_code"])
        self.assertNotIn("password", str(receipt))

    async def test_revoked_actor_pauses_with_receipt_and_uncertain_call_is_not_success(
        self,
    ):
        self.save(True)
        self.db.execute("UPDATE source_sync_policies SET next_due=1")
        self.allowed = False
        await self.service.poll_once()
        self.assertEqual(0, self.collector.collect.await_count)
        self.allowed = True
        receipt = self.service.inspect(self.owner, "finance")
        self.assertFalse(receipt["policy"]["enabled"])
        self.assertEqual("permission_denied", receipt["attempts"][0]["error_code"])
        self.collector.collect.side_effect = TimeoutError("private destination")
        await self.service.execute(self.owner, "finance")
        latest = self.service.inspect(self.owner, "finance")["attempts"][0]
        self.assertEqual("unknown", latest["status"])
        self.assertIsNone(latest["job_id"])
        self.assertNotIn("private destination", str(latest))


class SourceSyncApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_policy_config_cas_and_no_identity_or_destination_override(
        self,
    ):
        with ExitStack() as cleanup:
            directory = cleanup.enter_context(tempfile.TemporaryDirectory())
            app = create_app(
                AppSettings(
                    database_path=str(Path(directory) / "api.db"),
                    auth_mode="header",
                    auth_secret="sync-api-fixture-secret",
                    workspace_admins=frozenset({("org", "admin")}),
                ),
                business_runtime=BusinessRuntime(CapabilityExecutor([])),
            )
            cleanup.callback(app.state.platform.database.close)
            owner = {"X-Tenant-ID": "org", "X-User-ID": "admin"}
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                source = await client.post(
                    "/v1/data/sources",
                    headers=owner,
                    json={"name": "Sync fixture", "kind": "database"},
                )
                self.assertEqual(201, source.status_code, source.text)
                path = "/v1/data/sources/" + source.json()["id"]
                self.assertEqual(
                    200, (await client.get(path + "/sync", headers=owner)).status_code
                )
                policy = {"interval_seconds": 60, "enabled": False, "revision": None}
                absent = await client.put(path + "/sync", headers=owner, json=policy)
                self.assertEqual(400, absent.status_code, absent.text)
                connection = await client.put(
                    path + "/connection",
                    headers=owner,
                    json={
                        "host": "127.0.0.1",
                        "port": 1,
                        "database": "fixture",
                        "username": "fixture",
                        "password": "fixture-secret",
                        "schema": "public",
                        "relation": "approved_view",
                        "columns": ["id"],
                        "order_by": ["id"],
                        "sslmode": "prefer",
                        "max_rows": 100,
                    },
                )
                self.assertEqual(200, connection.status_code, connection.text)
                saved = await client.put(path + "/sync", headers=owner, json=policy)
                self.assertEqual(200, saved.status_code, saved.text)
                self.assertEqual(1, saved.json()["policy"]["revision"])
                self.assertNotIn("fixture-secret", saved.text)
                self.assertEqual(
                    409,
                    (
                        await client.put(path + "/sync", headers=owner, json=policy)
                    ).status_code,
                )
                self.assertEqual(
                    422,
                    (
                        await client.put(
                            path + "/sync",
                            headers=owner,
                            json={**policy, "actor_id": "other"},
                        )
                    ).status_code,
                )
                for caller in (
                    {"X-Tenant-ID": "org", "X-User-ID": "member"},
                    {"X-Tenant-ID": "other", "X-User-ID": "admin"},
                ):
                    for suffix in ("/sync", "/sync/run"):
                        response = await (
                            client.get(path + suffix, headers=caller)
                            if suffix == "/sync"
                            else client.post(path + suffix, headers=caller)
                        )
                        self.assertIn(response.status_code, (403, 404), response.text)
