"""Verify that configured managed publication replaces unscoped rag_search."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.contracts import Principal
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.publication import PipesHubPublicationConfig


class ManagedPublicationApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_tenant_retrieval_and_publication_inspection_are_scoped(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bindings.json"
            path.write_text(
                json.dumps(
                    [
                        {
                            "tenant_id": "tenant",
                            "user_id": "owner",
                            "upstream_user_id": "native-owner",
                            "token": "synthetic-auth",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            secret = "synthetic-managed-publication-test-auth"
            settings = AppSettings(
                database_path=":memory:",
                auth_mode="bearer",
                auth_secret=secret,
                require_remote_index=True,
                pipeshub_publication=PipesHubPublicationConfig(
                    "https://api.invalid",
                    "https://connector.invalid",
                    str(path),
                    "test-store",
                ),
            )
            app = create_app(settings)
            auth = HmacBearerAuthenticator(secret)

            def headers(tenant):
                return {
                    "Authorization": "Bearer "
                    + auth.create_token(Principal(tenant, "owner"))
                }

            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client,
            ):
                owner = headers("tenant")
                capabilities = await client.get("/v1/capabilities", headers=owner)
                self.assertEqual(capabilities.status_code, 200)
                self.assertIn(
                    "rag_search", {row["name"] for row in capabilities.json()}
                )
                result = await client.post(
                    "/v1/capabilities/rag_search/execute",
                    headers=owner,
                    json={"arguments": {"query": "search an empty catalog"}},
                )
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["output"]["evidence"], [])
                source = await client.post(
                    "/v1/data/sources",
                    headers=owner,
                    json={"name": "Fixture", "kind": "file"},
                )
                revision = await client.post(
                    "/v1/data/documents/text",
                    headers=owner,
                    json={
                        "source_id": source.json()["id"],
                        "document_key": "fixture",
                        "name": "fixture.txt",
                        "text": "Synthetic storage fixture",
                    },
                )
                self.assertEqual(revision.status_code, 202)
                endpoint = (
                    f"/v1/data/documents/{revision.json()['version']['id']}/publication"
                )
                self.assertEqual(
                    (await client.get(endpoint, headers=owner)).json(),
                    {"publication": None},
                )
                self.assertEqual(
                    (await client.get(endpoint, headers=headers("other"))).status_code,
                    403,
                )
