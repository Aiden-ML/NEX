"""Intake acceptance and tenant-scoped delivery inspection during transport outage."""

import unittest
from unittest.mock import patch

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import utc_now
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class OfflineQueue:
    """Keep queue failure deterministic; no network or credentials are involved."""

    def enqueue(self, task):
        raise ConnectionError("private-transport-body")

    def close(self):
        pass

    def ping(self):
        raise ConnectionError("private-transport-body")


class OutboxApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_durable_acceptance_delivery_metadata_and_tenant_auth(self):
        secret = "outbox-api-synthetic-secret"
        settings = AppSettings(
            database_path=":memory:",
            auth_mode="bearer",
            auth_secret=secret,
            queue_url="redis://unused",
        )
        with patch("agentic_rag.api.app.RedisJobQueue", return_value=OfflineQueue()):
            app = create_app(
                settings, business_runtime=BusinessRuntime(CapabilityExecutor([]))
            )
        authenticator = HmacBearerAuthenticator(secret)
        owner = Principal("tenant-a", "owner")
        headers = {"Authorization": "Bearer " + authenticator.create_token(owner)}
        other = {
            "Authorization": "Bearer "
            + authenticator.create_token(Principal("tenant-b", "other"))
        }
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            source = (
                await client.post(
                    "/v1/data/sources",
                    headers=headers,
                    json={"name": "Files", "kind": "file"},
                )
            ).json()
            response = await client.post(
                "/v1/data/documents/text",
                headers=headers,
                json={
                    "source_id": source["id"],
                    "document_key": "fixture",
                    "name": "fixture.txt",
                    "text": "Synthetic text survives queue outage.",
                },
            )
            self.assertEqual(response.status_code, 202)
            readiness = await client.get("/health/ready")
            self.assertEqual(readiness.status_code, 503)
            self.assertNotIn("private", readiness.text)
            job_id = response.json()["job_id"]
            endpoint = f"/v1/data/jobs/{job_id}/delivery"
            result = await client.get(endpoint, headers=headers)
            self.assertEqual(result.status_code, 200)
            delivery = result.json()["delivery"]
            self.assertEqual(delivery["status"], "pending")
            self.assertEqual(delivery["delivery_attempts"], 1)
            self.assertEqual(delivery["job_attempt"], 0)
            self.assertNotIn("private", result.text)
            self.assertNotIn("token", delivery)
            job = (await client.get(f"/v1/data/jobs/{job_id}", headers=headers)).json()
            self.assertEqual((job["status"], job["attempt"]), ("queued", 0))
            for request_headers, expected in (({}, 401), (other, 403)):
                self.assertEqual(
                    (await client.get(endpoint, headers=request_headers)).status_code,
                    expected,
                )
            self.assertEqual(
                (
                    await client.get("/v1/data/jobs/missing/delivery", headers=headers)
                ).status_code,
                404,
            )
            # Read-only inspection must not increment the transport counter.
            store = app.state.platform.data_service._store
            intents = store.list_pending_outbox(now=utc_now().replace(year=2100))
            self.assertEqual(intents[0].delivery_attempts, 1)
            restored = await client.post(endpoint, headers=headers)
            self.assertEqual(restored.status_code, 202)
            self.assertEqual(restored.json()["delivery"], delivery)

            unqueued = DataPlatformService(store, InMemoryIndexPublisher())
            version, historical_id = unqueued.ingest_text(
                owner,
                source_id=source["id"],
                document_key="historical",
                name="historical.txt",
                text="A document queued before transport was configured.",
            )
            historical = f"/v1/data/jobs/{historical_id}/delivery"
            self.assertEqual(
                (await client.post(historical, headers=other)).status_code, 403
            )
            restored = await client.post(historical, headers=headers)
            self.assertEqual(restored.status_code, 202)
            recovery = restored.json()["delivery"]
            self.assertEqual(
                (recovery["status"], recovery["delivery_attempts"]), ("pending", 0)
            )
            self.assertEqual(recovery["job_attempt"], 0)
            repeat = await client.post(historical, headers=headers)
            self.assertEqual(repeat.json()["delivery"], recovery)
            events = store.list_lineage(owner.tenant_id, version.id)
            self.assertEqual(
                sum(
                    event.event_type == "delivery_recovery_requested"
                    for event in events
                ),
                1,
            )
            backlog_url = f"/v1/data/sources/{source['id']}/delivery-backlog"
            backlog = await client.get(backlog_url, headers=headers)
            self.assertEqual(backlog.status_code, 200)
            self.assertEqual(backlog.json()["pending"], 2)
            self.assertEqual(backlog.json()["retrying"], 1)
            self.assertNotIn("private", backlog.text)
            self.assertEqual(
                (await client.get(backlog_url, headers=other)).status_code, 403
            )

    async def test_manual_job_has_null_delivery(self):
        app = create_app(
            AppSettings(database_path=":memory:"),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        headers = {"X-Tenant-ID": "manual", "X-User-ID": "owner"}
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            source = (
                await client.post(
                    "/v1/data/sources",
                    headers=headers,
                    json={"name": "Files", "kind": "file"},
                )
            ).json()
            result = (
                await client.post(
                    "/v1/data/documents/text",
                    headers=headers,
                    json={
                        "source_id": source["id"],
                        "document_key": "manual",
                        "name": "manual.txt",
                        "text": "Manual text.",
                    },
                )
            ).json()
            response = await client.get(
                f"/v1/data/jobs/{result['job_id']}/delivery", headers=headers
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"delivery": None})
            refused = await client.post(
                f"/v1/data/jobs/{result['job_id']}/delivery", headers=headers
            )
            self.assertEqual(refused.status_code, 400)
