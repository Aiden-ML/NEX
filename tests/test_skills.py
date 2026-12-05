"""Prove persistent skill isolation, revision checks and real tool-time access."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from agentic_rag.agent.service import AgentExecution
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.skills import Skills

BASE = "/v1/workspace/skills"
MANIFEST = "---\nname: expense-check\ndescription: Check expense evidence\n---\nCompare the receipt and report missing evidence."


class SkillTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = str(Path(self.directory.name) / "skills.db")
        self.agent = AsyncMock()
        self.agent.model_id = "test-only"
        self.app = create_app(
            AppSettings(
                database_path=self.path,
                auth_mode="header",
                workspace_admins=frozenset({("org", "admin")}),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([]), self.agent),
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)
        self.addCleanup(self.app.state.platform.database.close)

    def caller(self, user="owner", tenant="org"):
        return {"X-Tenant-ID": tenant, "X-User-ID": user}

    async def create(self, user="owner", **fields):
        response = await self.client.post(
            BASE, headers=self.caller(user), json={"manifest": MANIFEST, **fields}
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    async def test_private_skill_survives_reopen_but_is_not_visible_to_other_members_or_admin(
        self,
    ):
        skill = await self.create()
        for user, tenant in (("peer", "org"), ("admin", "org"), ("owner", "other")):
            response = await self.client.get(BASE, headers=self.caller(user, tenant))
            self.assertEqual(response.json(), [])
            denied = await self.client.get(
                f"{BASE}/{skill['id']}", headers=self.caller(user, tenant)
            )
            self.assertIn(denied.status_code, (403, 404))
        database = SQLiteDatabase(self.path)
        self.addCleanup(database.close)
        reopened = Skills(database, lambda caller: caller.user_id == "admin")
        self.assertEqual(
            reopened.get(Principal("org", "owner"), skill["id"])["manifest"], MANIFEST
        )
        self.assertEqual((await self.client.get(BASE)).status_code, 401)

    async def test_assignment_revocation_disable_and_concurrent_edits_take_effect_at_tool_read(
        self,
    ):
        skill = await self.create("admin", scope="enterprise", recipients=["peer"])
        database = self.app.state.platform.database
        service = Skills(database, lambda caller: caller.user_id == "admin")
        traces = []
        reader = service.tool(Principal("org", "peer"), [skill], traces.append)
        self.assertIn("Compare the receipt", reader(skill["id"])["instructions"])
        self.assertEqual(traces[-1].status, "success")
        fields = {
            "manifest": MANIFEST,
            "scope": "enterprise",
            "enabled": True,
            "recipients": [],
            "revision": 1,
        }
        updated = await self.client.put(
            f"{BASE}/{skill['id']}", headers=self.caller("admin"), json=fields
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertIn("error", reader(skill["id"]))
        self.assertEqual(traces[-1].status, "error")
        stale = await self.client.put(
            f"{BASE}/{skill['id']}", headers=self.caller("admin"), json=fields
        )
        self.assertEqual(stale.status_code, 409)
        fields.update(revision=2, enabled=False, recipients=["peer"])
        self.assertEqual(
            (
                await self.client.put(
                    f"{BASE}/{skill['id']}", headers=self.caller("admin"), json=fields
                )
            ).status_code,
            200,
        )
        self.assertIn("error", reader(skill["id"]))
        self.assertEqual(service.selection(Principal("org", "peer"), None), [])
        with self.assertRaises(ValueError):
            service.selection(Principal("org", "peer"), (skill["id"],))

    async def test_validation_and_enterprise_changes_are_server_enforced(self):
        for fields in (
            {"scope": "enterprise"},
            {"recipients": ["peer"]},
            {"manifest": "---\nname: bad name\ndescription: test\n---\nSteps"},
            {"manifest": "---\nname: expense-check\n---\nSteps"},
            {"owner_id": "admin"},
        ):
            response = await self.client.post(
                BASE, headers=self.caller(), json={"manifest": MANIFEST, **fields}
            )
            self.assertIn(response.status_code, (400, 403, 422), response.text)
        skill = await self.create("admin", scope="enterprise", recipients=["peer"])
        response = await self.client.put(
            f"{BASE}/{skill['id']}",
            headers=self.caller("peer"),
            json={"manifest": MANIFEST, "revision": 1},
        )
        self.assertEqual(response.status_code, 403)

    async def test_selected_and_auto_skills_are_available_to_the_actual_execution_window(
        self,
    ):
        skill = await self.create()
        observed = []

        async def execute(window, principal):
            traces = []
            tool = window.tool_provider(traces.append)[0]
            observed.append((window.instruction, tool(skill["id"])))
            return AgentExecution(
                "test-run",
                AgentResponse("Receipt reviewed", trace=tuple(traces)),
                "success",
            )

        self.agent.run_window.side_effect = execute
        chat = (
            await self.client.post(
                "/v1/workspace/chats",
                headers=self.caller(),
                json={"title": "Skill test"},
            )
        ).json()
        for selection in ({"skill_ids": [skill["id"]]}, {}):
            response = await self.client.post(
                f"/v1/workspace/chats/{chat['id']}/turns",
                headers=self.caller(),
                json={"message": "Check this expense", **selection},
            )
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.json()["status"], "succeeded")
            self.assertEqual(
                response.json()["result"]["response"]["trace"][0]["tool_name"],
                "read_skill",
            )
        self.assertIn("explicitly selected", observed[0][0])
        self.assertIn("autonomously", observed[1][0])
        self.assertEqual(
            observed[0][1]["instructions"],
            "Compare the receipt and report missing evidence.",
        )
