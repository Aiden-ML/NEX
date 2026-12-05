"""Authenticated lifecycle routes: recovery conflicts, tenant bounds and tombstones."""

import unittest
from contextlib import AsyncExitStack

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.jobs import JobService
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class DataLifecycleApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_configured_frontend_can_preflight_document_deletion(self):
        origin = "http://localhost:5173"
        app = create_app(
            AppSettings(database_path=":memory:", cors_origins=(origin,)),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            response = await client.options(
                "/v1/data/documents/fixture",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "DELETE",
                    "Access-Control-Request-Headers": "Authorization",
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["access-control-allow-origin"], origin)
            self.assertIn("DELETE", response.headers["access-control-allow-methods"])

    async def asyncSetUp(self):
        secret = "lifecycle-api-synthetic-secret"
        self.app = create_app(
            AppSettings(
                database_path=":memory:", auth_mode="bearer", auth_secret=secret
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        auth = HmacBearerAuthenticator(secret)
        self.owner = Principal("owner-tenant", "owner")
        self.headers = {"Authorization": "Bearer " + auth.create_token(self.owner)}
        self.other = {
            "Authorization": "Bearer "
            + auth.create_token(Principal("other-tenant", "other"))
        }
        self.stack = AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)
        await self.stack.enter_async_context(self.app.router.lifespan_context(self.app))
        self.client = await self.stack.enter_async_context(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url="http://test"
            )
        )
        source = (
            await self.client.post(
                "/v1/data/sources",
                headers=self.headers,
                json={"name": "Lifecycle fixture", "kind": "file"},
            )
        ).json()
        intake = await self.client.post(
            "/v1/data/documents/text",
            headers=self.headers,
            json={
                "source_id": source["id"],
                "document_key": "fixture",
                "name": "fixture.txt",
                "text": "Synthetic lifecycle content",
            },
        )
        self.assertEqual(intake.status_code, 202)
        self.version = intake.json()["version"]
        self.job_id = intake.json()["job_id"]
        self.base = f"/v1/data/documents/{self.version['id']}"

    async def test_mutations_require_auth_and_tenant_ownership(self):
        for method, suffix in (("POST", "/rebuild"), ("DELETE", "")):
            for headers, expected in (({}, 401), (self.other, 403)):
                response = await self.client.request(
                    method, self.base + suffix, headers=headers
                )
                self.assertEqual(response.status_code, expected)
        response = await self.client.get(self.base, headers=self.headers)
        self.assertEqual(response.json()["status"], "draft")

    async def test_text_intake_can_reuse_a_completed_job_without_exposing_body(self):
        processed = await self.client.post(
            self.base + "/process", headers=self.headers, json={"job_id": self.job_id}
        )
        self.assertEqual(processed.status_code, 200)
        response = await self.client.post(
            "/v1/data/documents/text",
            headers=self.headers,
            json={
                "source_id": self.version["source_id"],
                "document_key": "fixture",
                "name": "fixture.txt",
                "text": "Synthetic lifecycle content",
                "deduplicate": True,
            },
        )
        self.assertEqual(response.status_code, 202)
        result = response.json()
        self.assertEqual(result["job_id"], self.job_id)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["version"]["id"], self.version["id"])
        self.assertEqual(result["version"]["cleaned_text"], "")

    async def test_delete_cancels_old_processing_and_rebuilds_new_revision(self):
        for _ in range(2):
            response = await self.client.delete(self.base, headers=self.headers)
            self.assertEqual(response.status_code, 204)
            self.assertEqual(response.content, b"")
        response = await self.client.post(
            self.base + "/process", headers=self.headers, json={"job_id": self.job_id}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "deleted")
        job = (
            await self.client.get(f"/v1/data/jobs/{self.job_id}", headers=self.headers)
        ).json()
        self.assertEqual(job["status"], "cancelled")
        rebuilt = await self.client.post(self.base + "/rebuild", headers=self.headers)
        self.assertEqual(rebuilt.status_code, 202)
        version = rebuilt.json()["version"]
        self.assertEqual(version["version"], 2)
        self.assertEqual(version["raw_object_id"], self.version["raw_object_id"])
        self.assertNotEqual(version["id"], self.version["id"])
        processed = await self.client.post(
            f"/v1/data/documents/{version['id']}/process",
            headers=self.headers,
            json={"job_id": rebuilt.json()["job_id"]},
        )
        self.assertEqual(processed.status_code, 200)
        self.assertEqual(processed.json()["status"], "published")
        self.assertEqual(
            (await self.client.get(self.base, headers=self.headers)).json()["status"],
            "deleted",
        )

    async def test_stale_processing_selection_keeps_both_jobs_queued(self):
        next_version = await self.client.post(
            self.base + "/rebuild", headers=self.headers
        )
        self.assertEqual(next_version.status_code, 202, next_version.text)
        next_receipt = next_version.json()
        next_job = next_receipt["job_id"]
        next_path = f"/v1/data/documents/{next_receipt['version']['id']}"
        stale = await self.client.post(
            next_path + "/process", headers=self.headers, json={"job_id": self.job_id}
        )
        self.assertEqual(stale.status_code, 400, stale.text)
        for job_id in (self.job_id, next_job):
            job = await self.client.get(f"/v1/data/jobs/{job_id}", headers=self.headers)
            self.assertEqual(job.status_code, 200, job.text)
            self.assertEqual(
                (job.json()["status"], job.json()["attempt"]), ("queued", 0)
            )

        processed = await self.client.post(
            next_path + "/process", headers=self.headers, json={"job_id": next_job}
        )
        self.assertEqual(processed.status_code, 200, processed.text)
        self.assertEqual(processed.json()["status"], "published")

    async def test_busy_execution_returns_409_and_preserves_owner(self):
        service = self.app.state.platform.data_service
        store = service._store
        with (
            store.document_guard(self.owner.tenant_id, "fixture"),
            store.document_transaction(self.owner.tenant_id, "fixture"),
        ):
            lease = JobService(store).claim(
                self.owner.tenant_id, self.job_id, seconds=120
            )
        response = await self.client.post(
            self.base + "/process", headers=self.headers, json={"job_id": self.job_id}
        )
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(lease.token, response.text)
        self.assertEqual(store.get_lease(self.owner.tenant_id, self.job_id), lease)
