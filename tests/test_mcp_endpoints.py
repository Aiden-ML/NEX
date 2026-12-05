"""Verify deployment authorization for ordinary MCP endpoint selection."""

import json
import os
import unittest
from functools import partial
from unittest.mock import patch

import httpx2

from agentic_rag.contracts import Principal
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.runtime.mcp_endpoints import McpHttpEndpoints
from agentic_rag.runtime.mcp_services import McpServices

_ORIGINS_VAR = "AGENTIC_RAG_MCP_ALLOWED_ORIGINS"
_APPROVED = "https://tools.example.invalid"
_OTHER = "https://other.example.invalid"


class McpEndpointTests(unittest.IsolatedAsyncioTestCase):
    def test_unconfigured_production_requires_explicit_origins(self):
        with patch.dict(os.environ):
            os.environ.pop(_ORIGINS_VAR, None)
            production = McpHttpEndpoints.from_env(production=True)
            development = McpHttpEndpoints.from_env(production=False)
        with self.assertRaises(PermissionError):
            production.validate(f"{_APPROVED}/mcp")
        development.validate(f"{_APPROVED}/mcp")

    def test_origin_approval_uses_scheme_host_and_port(self):
        with patch.dict(
            os.environ, {_ORIGINS_VAR: f" {_APPROVED}:443 , http://tool:8080 "}
        ):
            endpoints = McpHttpEndpoints.from_env(production=True)
        endpoints.validate(f"{_APPROVED}/mcp")
        endpoints.validate("http://tool:8080/sse")
        for address in (
            f"{_OTHER}/mcp",
            f"{_APPROVED}:8443/mcp",
            "http://tool:8081/sse",
        ):
            with self.subTest(address=address), self.assertRaises(PermissionError):
                endpoints.validate(address)
        with (
            patch.dict(os.environ, {_ORIGINS_VAR: f"{_APPROVED}/mcp"}),
            self.assertRaisesRegex(ValueError, _ORIGINS_VAR),
        ):
            McpHttpEndpoints.from_env(production=True)

    def test_controlled_transport_uses_the_origin_host(self):
        with patch.dict(os.environ, {_ORIGINS_VAR: _APPROVED}):
            endpoints = McpHttpEndpoints.from_env(production=True)
        headers = {"Host": "tools.example.invalid"}
        with self.assertRaises(PermissionError):
            endpoints.validate(f"{_APPROVED}/mcp", header_names=headers)
        with self.assertRaises(PermissionError):
            endpoints.client(headers=headers)

    async def test_sdk_client_checks_each_request_before_dispatch(self):
        with patch.dict(os.environ, {_ORIGINS_VAR: _APPROVED}):
            endpoints = McpHttpEndpoints.from_env(production=True)
        received = []

        async def respond(request):
            received.append(str(request.url))
            return httpx2.Response(200)

        factory = partial(httpx2.AsyncClient, transport=httpx2.MockTransport(respond))
        with patch("agentic_rag.runtime.mcp_endpoints.httpx2.AsyncClient", factory):
            async with endpoints.client() as client:
                response = await client.get(f"{_APPROVED}/mcp")
                self.assertEqual(response.status_code, 200)
                with self.assertRaises(PermissionError):
                    await client.get(f"{_OTHER}/mcp")
        self.assertEqual(received, [f"{_APPROVED}/mcp"])

    async def test_saved_http_and_sse_connections_obey_updated_policy(self):
        database = SQLiteDatabase(":memory:")
        self.addCleanup(database.close)
        principal = Principal("tenant", "member")

        def settings(origins):
            with patch.dict(os.environ, {_ORIGINS_VAR: origins}):
                return McpHttpEndpoints.from_env(production=True)

        service = McpServices(
            database,
            "fixture-only",
            lambda _: False,
            http_endpoints=settings(_APPROVED),
        )
        blocked = McpServices(
            database, "fixture-only", lambda _: False, http_endpoints=settings(_OTHER)
        )
        for transport in ("http", "sse"):
            with self.subTest(transport=transport):
                definition = {"transport": transport, "url": f"{_APPROVED}/mcp"}
                document = json.dumps({"mcpServers": {transport: definition}})
                with self.assertRaises(PermissionError):
                    blocked.save_document(principal, document=document)
                (saved,) = service.save_document(principal, document=document)
                with self.assertRaises(PermissionError):
                    blocked.save_document(
                        principal,
                        document=document,
                        service_id=saved["id"],
                        revision=saved["revision"],
                    )
                with patch.object(blocked.http_endpoints, "client") as client:
                    with self.assertRaises(PermissionError):
                        await blocked.discover(principal, saved["id"])
                    with self.assertRaises(PermissionError):
                        await blocked.invoke(principal, saved["id"], "read", {})
                    client.assert_not_called()
