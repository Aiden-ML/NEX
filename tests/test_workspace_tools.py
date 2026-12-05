"""Verify tool persistence, tenant isolation and grants at actual invocation time."""

import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import mcp_types
import uvicorn
from mcp.server.mcpserver import MCPServer

from agentic_rag.agent.service import AgentExecution
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.mcp_services import McpConnectionError, McpServices
from agentic_rag.runtime.subagents import Subagents


class WorkspaceToolsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = create_app(
            AppSettings(
                database_path=str(Path(directory.name) / "tools.db"),
                auth_mode="header",
                auth_secret="isolated-workspace-tools-secret",
                workspace_admins=frozenset({("org", "admin")}),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        self.addCleanup(self.app.state.platform.database.close)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)

    def caller(self, user="admin", tenant="org"):
        return {"X-Tenant-ID": tenant, "X-User-ID": user}

    async def test_unavailable_automatic_mcp_does_not_disable_unrelated_chat(self):
        response = await self.client.post(
            "/v1/workspace/mcp/import",
            headers=self.caller(),
            json={
                "document": json.dumps(
                    {
                        "mcpServers": {
                            "unavailable": {
                                "url": "http://127.0.0.1:1/mcp",
                                "timeout": 1,
                            }
                        }
                    }
                )
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        service_id = response.json()[0]["id"]
        service = McpServices(
            self.app.state.platform.database,
            "isolated-workspace-tools-secret",
            lambda caller: caller.user_id == "admin",
        )
        caller = Principal("org", "admin")
        catalog, _ = await service.agent_tools(caller)
        self.assertEqual(catalog[0]["tools"], [])
        self.assertIn("unavailable", catalog[0])
        with self.assertRaises(McpConnectionError):
            await service.agent_tools(caller, [service_id])

    async def test_mcp_real_protocol_and_write_gate(self):
        server = MCPServer("QA synthetic calculations")
        writes = []

        @server.tool(annotations=mcp_types.ToolAnnotations(readOnlyHint=True))
        def add(left: int, right: int) -> int:
            """Add synthetic fixture values."""
            return left + right

        @server.tool(annotations=mcp_types.ToolAnnotations(readOnlyHint=True))
        def multiply(left: int, right: int) -> int:
            """Multiply synthetic fixture values."""
            return left * right

        @server.tool()
        def write_unannotated() -> str:
            """An unannotated fixture must require write approval."""
            writes.append("executed")
            return "fixture write"

        import socket

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.close()
        runtime = uvicorn.Server(
            uvicorn.Config(
                server.streamable_http_app(),
                host="127.0.0.1",
                port=port,
                log_level="error",
            )
        )
        thread = threading.Thread(target=runtime.run, daemon=True)
        thread.start()
        for _ in range(100):
            if runtime.started:
                break
            await asyncio.sleep(0.02)
        self.assertTrue(runtime.started)
        self.addCleanup(lambda: setattr(runtime, "should_exit", True))
        fields = {
            "document": json.dumps(
                {
                    "mcpServers": {
                        "fixture": {
                            "url": f"http://127.0.0.1:{port}/mcp",
                            "allow_tools": ["add", "multiply", "write_unannotated"],
                            "read_only_tools": ["add"],
                        }
                    }
                }
            ),
            "scope": "enterprise",
            "recipients": ["member"],
        }
        response = await self.client.post(
            "/v1/workspace/mcp/import", headers=self.caller(), json=fields
        )
        self.assertEqual(response.status_code, 201, response.text)
        service_id = response.json()[0]["id"]
        path = "/v1/workspace/mcp/" + service_id
        discovery = await self.client.post(
            path + "/connect", headers=self.caller("member")
        )
        self.assertEqual(discovery.status_code, 200, discovery.text)
        self.assertEqual(
            {
                item["name"]: item["requires_write_approval"]
                for item in discovery.json()["tools"]
            },
            {"add": False, "multiply": True, "write_unannotated": True},
        )
        result = await self.client.post(
            path + "/tools/add/call",
            headers=self.caller("member"),
            json={"arguments": {"left": 480, "right": 480}},
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn("960", str(result.json()["result"]))
        result = await self.client.post(
            path + "/tools/multiply/call",
            headers=self.caller("member"),
            json={"arguments": {"left": 2, "right": 3}},
        )
        self.assertEqual(result.status_code, 403, result.text)
        service = McpServices(
            self.app.state.platform.database,
            "isolated-workspace-tools-secret",
            lambda caller: caller.user_id == "admin",
        )
        evidence, traces = [], []
        catalog, factory = await service.agent_tools(
            Principal("org", "member"), [service_id], evidence_sink=evidence.append
        )
        self.assertEqual(catalog[0]["tools"], discovery.json()["tools"])
        receipt = await factory(traces.append)[0](
            service_id, "add", {"left": 480, "right": 480}
        )
        self.assertEqual(receipt["status"], "success")
        self.assertIn("960", evidence[0].content)
        self.assertEqual(receipt["evidence"][0]["id"], evidence[0].id)
        self.assertEqual(traces[0].evidence_ids, (evidence[0].id,))
        denied = await self.client.post(
            path + "/tools/write_unannotated/call",
            headers=self.caller("member"),
            json={"arguments": {}},
        )
        self.assertEqual(denied.status_code, 403, denied.text)
        reviewed = []

        async def request_write(identifier, tool_name, arguments, revision):
            reviewed.append((identifier, tool_name, arguments, revision))
            return {"id": "operation_fixture", "status": "pending"}

        pending_traces = []
        _, pending_factory = await service.agent_tools(
            Principal("org", "member"), [service_id], request_write=request_write
        )
        pending = await pending_factory(pending_traces.append)[0](
            service_id, "write_unannotated", {}
        )
        self.assertEqual("approval_required", pending["status"])
        self.assertEqual("operation_fixture", pending["operation_id"])
        self.assertEqual(
            "operation_fixture", pending_traces[0].metadata["operation_id"]
        )
        self.assertEqual([], writes)
        self.assertEqual([(service_id, "write_unannotated", {}, 1)], reviewed)
        self.assertEqual("approval_required", pending_traces[0].status)
        confirmed = await service.invoke(
            Principal("org", "member"),
            service_id,
            "write_unannotated",
            {},
            allow_write=True,
            expected_revision=1,
        )
        self.assertEqual("success", confirmed["status"])
        self.assertEqual(["executed"], writes)
        before = len(writes)
        check_access = service._recheck

        def revoke_after_write(*arguments):
            if len(writes) > before:
                raise PermissionError(
                    "Fixture access revoked after the actual tool call"
                )
            return check_access(*arguments)

        with (
            patch.object(service, "_recheck", side_effect=revoke_after_write),
            self.assertRaises(McpConnectionError) as unknown,
        ):
            await service.invoke(
                Principal("org", "member"),
                service_id,
                "write_unannotated",
                {},
                allow_write=True,
                expected_revision=1,
            )
        self.assertIn("may have executed", str(unknown.exception))
        self.assertEqual(before + 1, len(writes))
        for user, tenant in (("other", "org"), ("member", "other")):
            denied = await self.client.get(path, headers=self.caller(user, tenant))
            self.assertIn(denied.status_code, (403, 404))
        fields.update(revision=1, recipients=[])
        self.assertEqual(
            (
                await self.client.put(path, headers=self.caller(), json=fields)
            ).status_code,
            200,
        )
        self.assertEqual(
            (
                await self.client.post(
                    path + "/tools/add/call",
                    headers=self.caller("member"),
                    json={"arguments": {"left": 1, "right": 2}},
                )
            ).status_code,
            403,
        )
        runtime.should_exit = True
        await asyncio.to_thread(thread.join, 5)

    async def test_subagent_assignment_does_not_grant_model_and_revoked_child_result_is_suppressed(
        self,
    ):
        model = (
            await self.client.post(
                "/v1/workspace/models",
                headers=self.caller(),
                json={
                    "name": "fixture model",
                    "base_url": "https://example.invalid/v1",
                    "model": "fixture",
                    "api_key": "synthetic-key",
                    "scope": "enterprise",
                },
            )
        ).json()
        fields = {
            "name": "Reviewer",
            "role_key": "reviewer",
            "description": "Review synthetic values",
            "instructions": "Compute the sum.",
            "model_connection_id": model["id"],
            "scope": "enterprise",
            "recipients": ["member"],
        }
        response = await self.client.post(
            "/v1/workspace/subagents", headers=self.caller(), json=fields
        )
        self.assertEqual(response.status_code, 201, response.text)
        child_id = response.json()["id"]
        path = "/v1/workspace/subagents/" + child_id
        visible = (await self.client.get(path, headers=self.caller("member"))).json()
        self.assertFalse(visible["can_run"])
        result = await self.client.post(
            path + "/runs", headers=self.caller("member"), json={"task": "compute 1+2"}
        )
        self.assertEqual(result.status_code, 403)
        model_fields = {
            key: model[key]
            for key in (
                "name",
                "base_url",
                "model",
                "scope",
                "enabled",
                "revision",
                "extra_body",
                "max_tokens",
            )
        }
        model_fields["recipients"] = ["member"]
        self.assertEqual(
            (
                await self.client.put(
                    "/v1/workspace/models/" + model["id"],
                    headers=self.caller(),
                    json=model_fields,
                )
            ).status_code,
            200,
        )
        models = self.app.state.model_services
        service = Subagents(
            self.app.state.platform.database,
            models,
            lambda caller: caller.user_id == "admin",
        )
        principal = Principal("org", "member")
        selected = service.selection(principal, None)
        traces = []

        async def native_invoke(declaration, task):
            service.save(
                Principal("org", "admin"),
                {**fields, "enabled": False, "timeout_seconds": 120},
                subagent_id=child_id,
                revision=1,
            )
            return AgentExecution(
                "fixture", AgentResponse("sensitive child result"), "success"
            )

        tool = service.tool(principal, selected, traces.append, native_invoke)
        result = await tool(child_id, "compute 1+2")
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["response"])
        self.assertEqual(result["error_code"], "permission_changed")
        self.assertEqual(traces[-1].status, "error")
        self.assertNotIn("sensitive child result", str(result))
