"""Signed identity, effective resource access and grant mutations through ASGI."""

import unittest
from contextlib import AsyncExitStack
from json import dumps
from unittest.mock import patch

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class DataAccessApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        secret = "access-api-synthetic-secret"
        self.auth = HmacBearerAuthenticator(secret)
        self.app = create_app(
            AppSettings(
                database_path=":memory:",
                auth_mode="bearer",
                auth_secret=secret,
                cors_origins=("http://localhost:5173",),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        self.stack = AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)
        await self.stack.enter_async_context(self.app.router.lifespan_context(self.app))
        self.client = await self.stack.enter_async_context(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url="http://test"
            )
        )
        self.owner, self.peer = self.headers("owner"), self.headers("peer")
        self.source = (
            await self.client.post(
                "/v1/data/sources",
                headers=self.owner,
                json={"name": "Private", "kind": "file"},
            )
        ).json()
        intake = (
            await self.client.post(
                "/v1/data/documents/text",
                headers=self.owner,
                json={
                    "source_id": self.source["id"],
                    "document_key": "key",
                    "name": "fixture.txt",
                    "text": "Synthetic private text",
                },
            )
        ).json()
        self.version, self.job = intake["version"], intake["job_id"]
        self.document_path = f"/v1/data/documents/{self.version['id']}"
        self.source_path = f"/v1/data/sources/{self.source['id']}"

    def headers(self, user_id, tenant="tenant"):
        return {
            "Authorization": "Bearer "
            + self.auth.create_token(Principal(tenant, user_id))
        }

    async def test_text_intake_checks_identity_before_reading_json(self):
        reads = []

        async def content():
            reads.append(True)
            yield b'{"text":"Sample document"}'

        response = await self.client.post(
            "/v1/data/documents/text",
            headers={"Content-Type": "application/json"},
            content=content(),
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(reads, [])

    async def test_text_intake_caps_fixed_length_and_streamed_json(self):
        body = dumps(
            {
                "source_id": self.source["id"],
                "document_key": "new-key",
                "name": "sample.txt",
                "text": "Sample document",
            }
        ).encode()

        async def chunks():
            yield body[:32]
            yield body[32:]

        headers = {**self.owner, "Content-Type": "application/json"}
        with patch("agentic_rag.api.data_files._TEXT_REQUEST_BYTES", len(body) - 1):
            for content in (body, chunks()):
                response = await self.client.post(
                    "/v1/data/documents/text", headers=headers, content=content
                )
                self.assertEqual(response.status_code, 413)
                self.assertEqual(
                    response.json()["detail"], "JSON body exceeds the byte limit"
                )

    async def test_text_intake_validates_the_json_envelope(self):
        path = "/v1/data/documents/text"
        headers = {**self.owner, "Content-Type": "application/vnd.nex+json"}
        response = await self.client.post(
            path, headers=headers, content=b'{"text":"Sample document"}'
        )
        self.assertEqual(response.status_code, 422)
        details = response.json()["detail"]
        self.assertIn(["body", "source_id"], [detail["loc"] for detail in details])
        self.assertNotIn("Sample document", response.text)
        response = await self.client.post(
            path,
            headers=headers,
            content=dumps(
                {
                    "source_id": self.source["id"],
                    "document_key": "vendor-json",
                    "name": "sample.txt",
                    "text": "Sample document",
                }
            ),
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["status"], "queued")

    async def test_same_tenant_and_forged_worker_cannot_access_unguarded_resources(
        self,
    ):
        self.assertEqual(
            (await self.client.get("/v1/data/sources", headers=self.peer)).json(), []
        )
        for endpoint in (
            self.document_path,
            f"/v1/data/jobs/{self.job}",
            f"/v1/data/jobs/{self.job}/delivery",
            self.document_path + "/lineage",
            self.source_path + "/permissions",
        ):
            self.assertEqual(
                (await self.client.get(endpoint, headers=self.peer)).status_code, 403
            )
        for headers in (
            self.peer,
            {**self.headers("worker:consumer"), "X-System": "true"},
            self.headers("owner", "other-tenant"),
        ):
            response = await self.client.post(
                self.document_path + "/process",
                headers=headers,
                json={"job_id": self.job},
            )
            self.assertEqual(response.status_code, 403)
        self.assertEqual((await self.client.get(self.document_path)).status_code, 401)

    async def test_reader_grant_revocation_and_document_inheritance(self):
        path = self.source_path + "/permissions/peer"
        owned = await self.client.get("/v1/data/sources", headers=self.owner)
        self.assertEqual(owned.json()[0]["access_role"], "manager")
        self.assertEqual(
            (await self.client.get("/v1/data/sources", headers=self.peer)).json(), []
        )
        response = await self.client.put(
            path, headers=self.owner, json={"role": "reader"}
        )
        self.assertEqual(response.status_code, 204)
        readable = await self.client.get("/v1/data/sources", headers=self.peer)
        self.assertEqual(readable.json()[0]["access_role"], "reader")
        self.assertEqual(
            (await self.client.get(self.document_path, headers=self.peer)).status_code,
            200,
        )
        store = self.app.state.platform.data_service._store
        with patch.object(store, "get_job", wraps=store.get_job) as get_job:
            read_only = await self.client.post(
                self.document_path + "/process",
                headers=self.peer,
                json={"job_id": self.job},
            )
        self.assertEqual(read_only.status_code, 403, read_only.text)
        get_job.assert_not_called()
        self.assertEqual(
            (
                await self.client.post(
                    self.document_path + "/rebuild", headers=self.peer
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.delete(self.document_path, headers=self.peer)
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.get(
                    self.document_path + "/permissions", headers=self.peer
                )
            ).status_code,
            403,
        )
        response = await self.client.patch(
            self.document_path + "/permissions",
            headers=self.owner,
            json={"inherit_from_source": False},
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(
            (await self.client.get(self.document_path, headers=self.peer)).status_code,
            403,
        )
        response = await self.client.put(
            self.document_path + "/permissions/peer",
            headers=self.owner,
            json={"role": "reader"},
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(
            (await self.client.delete(path, headers=self.owner)).status_code, 204
        )
        self.assertEqual(
            (await self.client.get(self.document_path, headers=self.peer)).status_code,
            200,
        )
        audit = (
            await self.client.get(
                self.document_path + "/permissions", headers=self.owner
            )
        ).json()
        self.assertEqual(audit["policy"]["owner_id"], "owner")
        self.assertEqual(
            {event["action"] for event in audit["audit"]},
            {"created", "inheritance", "grant"},
        )

    async def test_owner_fields_and_self_escalation_are_rejected(self):
        path = self.source_path + "/permissions/peer"
        for payload in ({"role": "reader", "owner_id": "peer"}, {"role": "owner"}):
            self.assertEqual(
                (
                    await self.client.put(path, headers=self.owner, json=payload)
                ).status_code,
                422,
            )
        self.assertEqual(
            (
                await self.client.put(path, headers=self.peer, json={"role": "manager"})
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.delete(
                    self.source_path + "/permissions/owner", headers=self.owner
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.patch(
                    self.document_path + "/permissions",
                    headers=self.owner,
                    json={"inherit_from_source": "false"},
                )
            ).status_code,
            422,
        )

    async def test_direct_document_grant_applies_across_versions(self):
        processed = await self.client.post(
            self.document_path + "/process",
            headers=self.owner,
            json={"job_id": self.job},
        )
        self.assertEqual(processed.status_code, 200, processed.text)
        granted = await self.client.put(
            self.document_path + "/permissions/peer",
            headers=self.owner,
            json={"role": "reader"},
        )
        self.assertEqual(granted.status_code, 204, granted.text)

        rebuilt = await self.client.post(
            self.document_path + "/rebuild", headers=self.owner
        )
        self.assertEqual(rebuilt.status_code, 202, rebuilt.text)
        next_version = rebuilt.json()["version"]["id"]
        self.assertNotEqual(next_version, self.version["id"])
        next_path = f"/v1/data/documents/{next_version}"
        version_paths = (self.document_path, next_path)
        for path in version_paths:
            self.assertEqual(
                (await self.client.get(path, headers=self.peer)).status_code, 200
            )

        revoked = await self.client.delete(
            next_path + "/permissions/peer", headers=self.owner
        )
        self.assertEqual(revoked.status_code, 204, revoked.text)
        for path in version_paths:
            self.assertEqual(
                (await self.client.get(path, headers=self.peer)).status_code, 403
            )

    async def test_editor_can_process_and_rebuild_but_cannot_share(self):
        response = await self.client.put(
            self.source_path + "/permissions/peer",
            headers=self.owner,
            json={"role": "editor"},
        )
        self.assertEqual(response.status_code, 204)
        response = await self.client.post(
            self.document_path + "/process",
            headers=self.peer,
            json={"job_id": self.job},
        )
        self.assertEqual(response.status_code, 200)
        response = await self.client.post(
            self.document_path + "/rebuild", headers=self.peer
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(
            (
                await self.client.get(
                    f"/v1/data/documents/{response.json()['version']['id']}",
                    headers=self.peer,
                )
            ).status_code,
            200,
        )
        self.assertEqual(
            (
                await self.client.put(
                    self.source_path + "/permissions/third",
                    headers=self.peer,
                    json={"role": "reader"},
                )
            ).status_code,
            403,
        )

    async def test_frontend_preflights_permission_methods(self):
        for method in ("PUT", "PATCH", "DELETE"):
            response = await self.client.options(
                self.document_path + "/permissions",
                headers={
                    "Origin": "http://localhost:5173",
                    "Access-Control-Request-Method": method,
                    "Access-Control-Request-Headers": "Authorization,Content-Type",
                },
            )
            self.assertEqual(response.status_code, 200)
