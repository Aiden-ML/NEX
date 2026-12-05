"""Preview only authorized published text; metadata endpoints stay body-free."""

import unittest
from contextlib import AsyncExitStack

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class DocumentPreviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        secret = "document-preview-test-only"
        self.auth = HmacBearerAuthenticator(secret)
        self.app = create_app(
            AppSettings(
                database_path=":memory:", auth_mode="bearer", auth_secret=secret
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        stack = AsyncExitStack()
        self.addAsyncCleanup(stack.aclose)
        await stack.enter_async_context(self.app.router.lifespan_context(self.app))
        self.client = await stack.enter_async_context(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url="http://test"
            )
        )
        self.owner, self.peer = self.headers("owner"), self.headers("peer")
        source = await self.client.post(
            "/v1/data/sources",
            headers=self.owner,
            json={"name": "Fixture", "kind": "file"},
        )
        self.source_id = source.json()["id"]
        intake = await self.client.post(
            "/v1/data/documents/text",
            headers=self.owner,
            json={
                "source_id": self.source_id,
                "document_key": "fixture",
                "name": "fixture.txt",
                "text": "Synthetic preview text. " * 2000,
            },
        )
        self.version = intake.json()["version"]
        self.job_id = intake.json()["job_id"]
        self.path = f"/v1/data/documents/{self.version['id']}"

    def headers(self, user, tenant="tenant"):
        return {
            "Authorization": "Bearer " + self.auth.create_token(Principal(tenant, user))
        }

    async def publish(self):
        response = await self.client.post(
            self.path + "/process", headers=self.owner, json={"job_id": self.job_id}
        )
        self.assertEqual(response.status_code, 200)

    async def test_preview_pages_published_text_and_keeps_inspection_body_free(self):
        # Regression: QA-KB-002 - no authenticated file content preview existed.
        await self.publish()
        response = await self.client.get(
            self.path + "/preview?limit=20", headers=self.owner
        )
        self.assertEqual(response.status_code, 200)
        page = response.json()
        self.assertEqual(page["text"], "Synthetic preview te")
        self.assertEqual(page["next_offset"], 20)
        self.assertGreater(page["total_characters"], 20)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        next_page = await self.client.get(
            self.path + "/preview?offset=20&limit=20", headers=self.owner
        )
        self.assertEqual(next_page.json()["offset"], 20)
        inspected = await self.client.get(self.path, headers=self.owner)
        self.assertNotIn("cleaned_text", inspected.json())
        beyond = await self.client.get(
            self.path + f"/preview?offset={page['total_characters']}",
            headers=self.owner,
        )
        self.assertEqual(beyond.json()["text"], "")
        self.assertIsNone(beyond.json()["next_offset"])

    async def test_preview_rechecks_grants_and_blocks_other_tenants_and_deleted_versions(
        self,
    ):
        await self.publish()
        self.assertEqual(
            (await self.client.get(self.path + "/preview")).status_code, 401
        )
        for headers in (self.peer, self.headers("owner", "another")):
            response = await self.client.get(self.path + "/preview", headers=headers)
            self.assertIn(response.status_code, (403, 404))
        grant = f"/v1/data/sources/{self.source_id}/permissions/peer"
        await self.client.put(grant, headers=self.owner, json={"role": "reader"})
        response = await self.client.get(self.path + "/preview", headers=self.peer)
        self.assertEqual(response.status_code, 200)
        await self.client.delete(grant, headers=self.owner)
        response = await self.client.get(self.path + "/preview", headers=self.peer)
        self.assertEqual(response.status_code, 403)
        await self.client.delete(self.path, headers=self.owner)
        response = await self.client.get(self.path + "/preview", headers=self.owner)
        self.assertEqual(response.status_code, 409)

    async def test_draft_and_invalid_paging_do_not_expose_unprocessed_content(self):
        response = await self.client.get(self.path + "/preview", headers=self.owner)
        self.assertEqual(response.status_code, 409)
        for query in ("offset=-1", "offset=2147483648", "limit=0", "limit=20001"):
            with self.subTest(query=query):
                response = await self.client.get(
                    self.path + "/preview?" + query, headers=self.owner
                )
                self.assertEqual(response.status_code, 422)
