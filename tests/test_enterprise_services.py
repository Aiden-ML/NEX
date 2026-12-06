"""Real isolated API/storage coverage for dynamic enterprise service entitlements."""

import asyncio
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from mcp import types as mcp_types

from agentic_rag.agent.service import AgentExecution, AgentService
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.mcp_services import McpServices
from agentic_rag.runtime.subagents import Subagents
from agentic_rag.runtime.web_search import WebSearch

BASE = "/v1/workspace/access"
SECRET = "enterprise-service-isolated-test-secret"


class EnterpriseServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = create_app(
            AppSettings(
                database_path=str(Path(directory.name) / "services.db"),
                auth_mode="header",
                auth_secret=SECRET,
                workspace_admins=frozenset({("org", "admin")}),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        self.db = self.app.state.platform.database
        self.addCleanup(self.db.close)
        self.access = self.app.state.platform.enterprise_access
        self.models = self.app.state.model_services
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)
        self.model_fields = {
            "name": "Enterprise fixture",
            "base_url": "https://example.invalid/v1",
            "model": "synthetic",
            "api_key": "synthetic-never-public",
            "scope": "enterprise",
            "enabled": True,
            "recipients": [],
            "max_tokens": 512,
        }
        model = await self.client.post(
            "/v1/workspace/models", headers=self.headers(), json=self.model_fields
        )
        self.assertEqual(model.status_code, 201, model.text)
        self.model = model.json()
        imported = await self.client.post(
            "/v1/workspace/mcp/import",
            headers=self.headers(),
            json={
                "scope": "enterprise",
                "document": json.dumps(
                    {
                        "mcpServers": {
                            "fixture": {
                                "url": "https://example.invalid/mcp",
                                "read_only_tools": ["read_fixture"],
                            }
                        }
                    }
                ),
            },
        )
        self.assertEqual(imported.status_code, 201, imported.text)
        self.mcp = imported.json()[0]
        subagent = await self.client.post(
            "/v1/workspace/subagents",
            headers=self.headers(),
            json={
                "name": "Reviewer",
                "role_key": "reviewer",
                "description": "Synthetic review",
                "instructions": "Review synthetic input",
                "model_connection_id": self.model["id"],
                "scope": "enterprise",
            },
        )
        self.assertEqual(subagent.status_code, 201, subagent.text)
        self.child = subagent.json()
        self.engine = {
            "id": "search_" + "1" * 32,
            "name": "Search fixture",
            "provider": "searxng",
            "endpoint": "https://example.invalid/search",
            "enabled": True,
            "recipients": [],
        }
        search = await self.client.put(
            "/v1/workspace/web-search",
            headers=self.headers(),
            json={
                "revision": 0,
                "default_id": self.engine["id"],
                "engines": [self.engine],
            },
        )
        self.assertEqual(search.status_code, 200, search.text)
        self.refs = [
            {"kind": kind, "id": item["id"]}
            for kind, item in (
                ("model", self.model),
                ("mcp", self.mcp),
                ("subagent", self.child),
                ("search_engine", self.engine),
            )
        ]
        self.member = Principal("org", "member")

    def headers(self, user="admin", tenant="org"):
        return {"X-Tenant-ID": tenant, "X-User-ID": user}

    async def role(self, refs=None):
        result = await self.client.post(
            BASE + "/roles",
            headers=self.headers(),
            json={
                "name": "Engineer",
                "source_ids": [],
                "service_refs": self.refs if refs is None else refs,
            },
        )
        self.assertEqual(result.status_code, 201, result.text)
        role = result.json()
        assigned = await self.client.put(
            BASE + "/members/member/role",
            headers=self.headers(),
            json={"role_id": role["id"]},
        )
        self.assertEqual(assigned.status_code, 200, assigned.text)
        return role

    async def overrides(self, mode, refs=None):
        result = await self.client.put(
            BASE + "/members/member/service-overrides",
            headers=self.headers(),
            json={
                "overrides": [
                    {**item, "mode": mode}
                    for item in (self.refs if refs is None else refs)
                ],
            },
        )
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def assert_access(self, allowed, legacy=False):
        for ref in self.refs:
            with self.subTest(ref=ref):
                self.assertEqual(
                    self.access.allows_service(
                        self.member, ref["kind"], ref["id"], legacy
                    ),
                    allowed,
                )
        self.assertEqual(self.models.list(self.member)[0]["can_use"], allowed)
        mcp = McpServices(
            self.db,
            SECRET,
            self.access.is_admin,
            service_access=self.access.allows_service,
        )
        child = Subagents(
            self.db,
            self.models,
            self.access.is_admin,
            service_access=self.access.allows_service,
        )
        search = WebSearch(
            self.db,
            SECRET,
            self.access.is_admin,
            None,
            CapabilityExecutor([]),
            self.access.allows_service,
        )
        if allowed:
            mcp._use(self.member, self.mcp["id"])
            self.assertTrue(child.get(self.member, self.child["id"])["can_run"])
            search._select(self.member, self.engine["id"])
            self.models.resolve_connection(self.member, self.model["id"])
        else:
            for action in (
                lambda: mcp._use(self.member, self.mcp["id"]),
                lambda: child._active(self.member, self.child["id"]),
                lambda: self.models.resolve_connection(self.member, self.model["id"]),
            ):
                with self.assertRaises(PermissionError):
                    action()
            with self.assertRaises(CapabilityError):
                search._select(self.member, self.engine["id"])

    async def test_role_override_inheritance_and_legacy_compatibility(self):
        self.assert_access(False)
        role = await self.role()
        self.assert_access(True)
        # Old clients must not erase service selections when editing an existing rule.
        edited = await self.client.put(
            BASE + "/roles/" + role["id"],
            headers=self.headers(),
            json={"name": "Renamed", "source_ids": []},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(len(edited.json()["service_refs"]), 4)
        await self.overrides("deny")
        self.assert_access(False)
        self.assertFalse(
            self.access.allows_service(self.member, "model", self.model["id"], True)
        )
        await self.overrides("inherit")
        self.assert_access(True)
        cleared = await self.client.put(
            BASE + "/roles/" + role["id"],
            headers=self.headers(),
            json={"name": "Empty", "service_refs": []},
        )
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assert_access(False)
        self.assertTrue(
            self.access.allows_service(self.member, "model", self.model["id"], True)
        )
        await self.overrides("allow")
        self.assert_access(True)
        await self.overrides("inherit")
        self.assert_access(False)
        # A different tenant cannot inherit even when account IDs happen to match.
        self.assertFalse(
            self.access.allows_service(
                Principal("other", "member"), "model", self.model["id"]
            )
        )

    async def test_inventory_validation_and_atomic_patch_boundaries(self):
        personal = await self.client.post(
            "/v1/workspace/models",
            headers=self.headers(),
            json={**self.model_fields, "scope": "personal"},
        )
        inventory = await self.client.get(BASE + "/services", headers=self.headers())
        self.assertEqual(inventory.status_code, 200, inventory.text)
        self.assertEqual(
            {(item["kind"], item["id"]) for item in inventory.json()},
            {(item["kind"], item["id"]) for item in self.refs},
        )
        for item in inventory.json():
            self.assertEqual(set(item), {"kind", "id", "name", "enabled"})
        for headers in (self.headers("member"), self.headers("admin", "other")):
            self.assertEqual(
                (
                    await self.client.get(BASE + "/services", headers=headers)
                ).status_code,
                403,
            )
        for invalid in (
            {"kind": "model", "id": personal.json()["id"]},
            {"kind": "mcp", "id": self.model["id"]},
            {"kind": "model", "id": "missing"},
        ):
            result = await self.client.put(
                BASE + "/members/member/service-overrides",
                headers=self.headers(),
                json={
                    "overrides": [
                        {**self.refs[0], "mode": "allow"},
                        {**invalid, "mode": "allow"},
                    ]
                },
            )
            self.assertEqual(result.status_code, 404, result.text)
        self.assertEqual(
            (
                await self.client.get(
                    BASE + "/members/member/service-overrides", headers=self.headers()
                )
            ).json(),
            [],
        )
        self.access._managed_identity = lambda caller: (
            caller.user_id
            if caller.tenant_id == "org" and caller.user_id in {"admin", "member"}
            else None
        )
        missing = await self.client.get(
            BASE + "/members/outsider/service-overrides", headers=self.headers()
        )
        self.assertEqual(missing.status_code, 404)

    async def test_disabled_service_and_subagent_model_dependency(self):
        await self.role([item for item in self.refs if item["kind"] != "model"])
        child = await self.client.get(
            "/v1/workspace/subagents/" + self.child["id"],
            headers=self.headers("member"),
        )
        self.assertEqual(child.status_code, 200)
        self.assertFalse(child.json()["can_run"])

        await self.overrides("allow", [self.refs[0]])
        changed = await self.client.put(
            "/v1/workspace/models/" + self.model["id"],
            headers=self.headers(),
            json={**self.model_fields, "revision": 1, "enabled": False},
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        with self.assertRaises(PermissionError):
            self.models.resolve_connection(self.member, self.model["id"])
        child = await self.client.get(
            "/v1/workspace/subagents/" + self.child["id"],
            headers=self.headers("member"),
        )
        self.assertFalse(child.json()["can_run"])

    async def test_shared_subagent_history_belongs_to_each_caller(self):
        await self.role()
        path = f"/v1/workspace/subagents/{self.child['id']}/runs"
        callers = [self.headers(), self.headers("member")]
        execution = AgentExecution(
            "synthetic-run", AgentResponse("Synthetic result", [], []), "success", 1
        )
        run_ids = []
        with patch.object(AgentService, "_run", new_callable=AsyncMock) as generate:
            generate.return_value = execution
            for headers in callers:
                created = await self.client.post(
                    path, headers=headers, json={"task": "Review synthetic input"}
                )
                self.assertEqual(201, created.status_code, created.text)
                run = created.json()
                self.assertEqual("succeeded", run["status"])
                run_ids.append(run["id"])
            self.assertEqual(2, generate.await_count)
        self.assertNotEqual(run_ids[0], run_ids[1])

        for headers, run_id in zip(callers, run_ids, strict=True):
            history = await self.client.get(path, headers=headers)
            self.assertEqual(200, history.status_code, history.text)
            self.assertEqual([run_id], [run["id"] for run in history.json()])

        next_page = await self.client.get(
            path, headers=callers[1], params={"limit": 1, "offset": 1}
        )
        self.assertEqual(200, next_page.status_code, next_page.text)
        self.assertEqual([], next_page.json())

        other_tenant = await self.client.get(
            path, headers=self.headers("member", tenant="other-org")
        )
        self.assertEqual(404, other_tenant.status_code)

    async def test_enterprise_management_follows_the_current_administrator_roster(self):
        mcp_path = "/v1/workspace/mcp"
        child_path = "/v1/workspace/subagents"
        document = json.dumps(
            {"mcpServers": {"personal-fixture": {"url": "https://example.invalid/mcp"}}}
        )
        personal = await self.client.post(
            mcp_path + "/import", headers=self.headers(), json={"document": document}
        )
        self.assertEqual(201, personal.status_code, personal.text)
        personal_id = personal.json()[0]["id"]

        self.access.admins = frozenset({("org", "replacement")})
        replacement = self.headers("replacement")
        enterprise = [(mcp_path, self.mcp["id"]), (child_path, self.child["id"])]
        for path, service_id in enterprise:
            with self.subTest(path=path):
                catalog = await self.client.get(path, headers=self.headers())
                self.assertEqual(200, catalog.status_code, catalog.text)
                self.assertNotIn(service_id, {item["id"] for item in catalog.json()})
                current = await self.client.get(
                    f"{path}/{service_id}", headers=replacement
                )
                self.assertEqual(200, current.status_code, current.text)
                self.assertTrue(current.json()["can_manage"])

        personal = await self.client.get(
            f"{mcp_path}/{personal_id}", headers=self.headers()
        )
        self.assertEqual(200, personal.status_code, personal.text)
        self.assertTrue(personal.json()["can_manage"])

        grants = await self.client.put(
            BASE + "/members/admin/service-overrides",
            headers=replacement,
            json={
                "overrides": [
                    {**ref, "mode": "allow"}
                    for ref in self.refs
                    if ref["kind"] in {"mcp", "subagent", "model"}
                ]
            },
        )
        self.assertEqual(200, grants.status_code, grants.text)
        for path, service_id in enterprise:
            with self.subTest(path=path):
                assigned = await self.client.get(
                    f"{path}/{service_id}", headers=self.headers()
                )
                self.assertEqual(200, assigned.status_code, assigned.text)
                self.assertFalse(assigned.json()["can_manage"])
                self.assertNotIn("document", assigned.json())
                if path == child_path:
                    self.assertTrue(assigned.json()["can_run"])

    async def test_direct_grants_survive_role_removal_but_individual_deny_wins(self):
        role = await self.role()
        for table in (
            "workspace_models",
            "workspace_mcp_services",
            "workspace_subagents",
        ):
            self.db.execute(
                f"UPDATE {table} SET recipients=? WHERE tenant_id=?",
                (json.dumps(["member"]), "org"),
            )
        engine = {**self.engine, "recipients": ["member"]}
        saved = await self.client.put(
            "/v1/workspace/web-search",
            headers=self.headers(),
            json={"revision": 1, "default_id": engine["id"], "engines": [engine]},
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        deleted = await self.client.delete(
            BASE + "/roles/" + role["id"], headers=self.headers()
        )
        self.assertEqual(deleted.status_code, 204)
        self.assert_access(True, legacy=True)
        await self.overrides("deny")
        self.assert_access(False, legacy=True)
        await self.overrides("inherit")
        self.assert_access(True, legacy=True)

    async def test_permanent_search_removal_clears_rule_references(self):
        await self.role()
        await self.overrides("allow", [self.refs[-1]])
        removed = await self.client.put(
            "/v1/workspace/web-search",
            headers=self.headers(),
            json={"revision": 1, "default_id": None, "engines": []},
        )
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertFalse(
            self.access.allows_service(self.member, "search_engine", self.engine["id"])
        )
        rules = await self.client.get(BASE + "/roles", headers=self.headers())
        self.assertNotIn(self.refs[-1], rules.json()[0]["service_refs"])

    async def test_model_approval_clears_deny_atomically(self):
        await self.overrides("deny", [self.refs[0]])
        request = await self.client.post(
            "/v1/workspace/models/" + self.model["id"] + "/requests",
            headers=self.headers("member"),
            json={"reason": "Synthetic access"},
        )
        self.assertEqual(request.status_code, 201, request.text)
        url = "/v1/workspace/models/requests/" + request.json()["id"] + "/decision"
        with (
            patch.object(
                self.access,
                "_require_member",
                side_effect=RuntimeError("rollback fixture"),
            ),
            self.assertRaises(RuntimeError),
        ):
            await self.client.post(url, headers=self.headers(), json={"approved": True})
        self.assertFalse(self.models.list(self.member)[0]["can_use"])
        decided = await self.client.post(
            url, headers=self.headers(), json={"approved": True}
        )
        self.assertEqual(decided.status_code, 200, decided.text)
        self.assertTrue(self.models.list(self.member)[0]["can_use"])
        self.assertEqual(
            (
                await self.client.get(
                    BASE + "/members/member/service-overrides", headers=self.headers()
                )
            ).json(),
            [],
        )

    async def test_model_revocation_while_waiting_and_during_generation(self):
        await self.role()
        agent = self.models.agent(self.member, self.model["id"])
        await agent.execution_lock.acquire()
        with patch.object(AgentService, "_run", new_callable=AsyncMock) as generate:
            pending = asyncio.create_task(agent.ask("synthetic", self.member))
            await asyncio.sleep(0)
            await self.overrides("deny", [self.refs[0]])
            agent.execution_lock.release()
            with self.assertRaises(CapabilityError) as failure:
                await pending
            self.assertEqual(failure.exception.code, "access_denied")

            generate.assert_not_awaited()
        await self.overrides("inherit", [self.refs[0]])

        async def revoke(*_args, **_kwargs):
            await self.overrides("deny", [self.refs[0]])
            return AgentExecution(
                "synthetic-run",
                AgentResponse("hidden synthetic result", [], []),
                "success",
                1,
            )

        with patch.object(AgentService, "_run", side_effect=revoke):
            with self.assertRaises(CapabilityError) as failure:
                await agent.ask("synthetic", self.member)
            self.assertEqual(failure.exception.code, "access_denied")

    async def test_dynamic_role_revocation_suppresses_mcp_child_and_search_results(
        self,
    ):
        await self.role()
        access, member = self.access, self.member
        mcp_id, child_id, engine_id = (
            self.mcp["id"],
            self.child["id"],
            self.engine["id"],
        )

        class Session:
            async def list_tools(self, **_kwargs):
                return mcp_types.ListToolsResult(
                    tools=[
                        mcp_types.Tool(
                            name="write_fixture", inputSchema={"type": "object"}
                        ),
                        mcp_types.Tool(
                            name="read_fixture",
                            inputSchema={"type": "object"},
                            annotations=mcp_types.ToolAnnotations(readOnlyHint=True),
                        ),
                    ]
                )

            async def call_tool(self, _name, _arguments):
                access.store.set_service_override(
                    "org", "member", "mcp", mcp_id, "deny"
                )
                return mcp_types.CallToolResult(
                    content=[mcp_types.TextContent(type="text", text="hidden")]
                )

        @asynccontextmanager
        async def session(*_args):
            yield Session(), []

        mcp = McpServices(
            self.db, SECRET, access.is_admin, service_access=access.allows_service
        )
        with patch.object(mcp, "_session", side_effect=session):
            with self.assertRaises(PermissionError):
                await mcp.invoke(member, mcp_id, "write_fixture", {})
            # Write gate remains mandatory even with a role grant. A read tool result
            # revoked during its request is discarded by the same live resolver.
            with self.assertRaisesRegex(PermissionError, "not assigned"):
                await mcp.invoke(member, mcp_id, "read_fixture", {})
        child = Subagents(
            self.db, self.models, access.is_admin, service_access=access.allows_service
        )
        ticket = child.begin_delegated(member, child_id, "synthetic review")
        access.store.set_service_override("org", "member", "subagent", child_id, "deny")
        receipt = child.finish_delegated(
            member, ticket, AgentExecution("child", AgentResponse("hidden"), "success")
        )
        self.assertIsNone(receipt["result"])
        self.assertEqual(receipt["error_code"], "permission_changed")
        search = WebSearch(
            self.db,
            SECRET,
            access.is_admin,
            None,
            CapabilityExecutor([]),
            access.allows_service,
        )

        def handler(_request):
            access.store.set_service_override(
                "org", "member", "search_engine", engine_id, "deny"
            )
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "hidden",
                            "url": "https://example.com/reference",
                            "content": "synthetic",
                        }
                    ]
                },
            )

        transport_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with (
            patch(
                "agentic_rag.runtime.web_search.httpx.AsyncClient",
                return_value=transport_client,
            ),
            self.assertRaises(CapabilityError) as failure,
        ):
            await search.search(member, "synthetic")
        self.assertEqual(failure.exception.code, "access_denied")
