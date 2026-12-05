"""Exercise authenticated HTTP capability execution and bound upstream identity."""

import unittest

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.contracts import Evidence, Principal, RetrievalRequest, RetrievalResult
from agentic_rag.providers.pipeshub_gateway import PipesHubBinding, PipesHubGateway
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class BusinessApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_bound_user_gets_own_upstream_credential(self):
        authorizations = []

        async def respond(request):
            authorizations.append(request.headers["Authorization"])
            return httpx.Response(200, json={"chunks": []})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            gateway = PipesHubGateway(
                "https://pipeshub.example",
                (
                    PipesHubBinding("tenant", "alice", "alice-token"),
                    PipesHubBinding("tenant", "bob", "bob-token"),
                ),
                client=client,
            )
            for user in ("alice", "bob"):
                await gateway.search(
                    RetrievalRequest("test"),
                    Principal("tenant", user, "platform-token"),
                )
            await gateway.close()
            self.assertFalse(client.is_closed)
        self.assertEqual(authorizations, ["Bearer alice-token", "Bearer bob-token"])

    async def test_capability_api_uses_bearer_identity_and_rejects_model_supplied_scope(
        self,
    ):
        calls = []

        class Retriever:
            async def search(self, request, principal):
                calls.append(principal)
                return RetrievalResult(
                    request.query, (Evidence("a:1", "Policy", "Content"),)
                )

        runtime = BusinessRuntime(
            CapabilityExecutor([register_rag_search(Retriever())])
        )
        secret = "local-test-secret-for-business-api"
        app = create_app(
            AppSettings(
                database_path=":memory:", auth_mode="bearer", auth_secret=secret
            ),
            business_runtime=runtime,
        )
        principal = Principal("tenant-a", "user-a")
        headers = {
            "Authorization": f"Bearer {HmacBearerAuthenticator(secret).create_token(principal)}",
            "X-Tenant-ID": "attacker",
        }
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            self.assertEqual((await client.get("/v1/capabilities")).status_code, 401)
            catalog = await client.get("/v1/capabilities", headers=headers)
            self.assertEqual(catalog.json()[0]["name"], "rag_search")
            self.assertNotIn("token", str(catalog.json()))
            result = await client.post(
                "/v1/capabilities/rag_search/execute",
                headers=headers,
                json={"arguments": {"query": "policy"}},
            )
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["output"]["evidence"][0]["id"], "a:1")
            self.assertEqual(calls, [principal])
            invalid = await client.post(
                "/v1/capabilities/rag_search/execute",
                headers=headers,
                json={"arguments": {"query": "test", "tenant_id": "other"}},
            )
            self.assertEqual(invalid.status_code, 422)
            unknown = await client.post(
                "/v1/capabilities/unknown/execute",
                headers=headers,
                json={"arguments": {}},
            )
            self.assertEqual(unknown.status_code, 404)
            unconfigured = await client.post(
                "/v1/agent/chat", headers=headers, json={"message": "test"}
            )
            self.assertEqual(unconfigured.status_code, 503)

    async def test_gateway_cannot_fall_back_to_other_user_or_shared_platform_token(
        self,
    ):
        gateway = PipesHubGateway(
            "https://pipeshub.example",
            (PipesHubBinding("tenant-a", "user-a", "upstream-a"),),
        )
        try:
            for principal in (
                Principal("tenant-b", "user-a", "platform-token"),
                Principal("tenant-a", "user-b", "platform-token"),
            ):
                with self.assertRaises(CapabilityError) as raised:
                    await gateway.search(RetrievalRequest("private query"), principal)
                self.assertEqual(raised.exception.code, "access_denied")
        finally:
            await gateway.close()


if __name__ == "__main__":
    unittest.main()
