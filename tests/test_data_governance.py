"""Governance changes affect actual published text, retain raw input and stay tenant scoped."""

import tempfile
import unittest
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import (
    AccessAuditEvent,
    ResourceKind,
    ResourcePolicy,
)
from agentic_rag.data_platform.cleaning import CleaningError, StandardTextCleaner
from agentic_rag.persistence.sqlite import SQLiteDataPlatformStore
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.data_governance import DataGovernance, GovernedCleaner


class DataGovernanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_access_event_cursor_round_trips_full_length_ids_in_tenant(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        app = create_app(
            AppSettings(
                database_path=str(Path(directory.name) / "audit.db"),
                auth_mode="header",
                workspace_admins=frozenset({("org", "admin"), ("other", "admin")}),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        database = app.state.platform.database
        self.addCleanup(database.close)
        store = SQLiteDataPlatformStore(database)
        since = datetime(2026, 12, 1, tzinfo=UTC)
        event_ids = [f"{index:03d}" + "-" * 253 for index in range(101)]
        for tenant_id, ids in (("org", event_ids), ("other", ["foreign-event"])):
            store.save_resource_policy(
                ResourcePolicy(tenant_id, ResourceKind.SOURCE, "shared-id", "admin")
            )
            for event_id in ids:
                store.save_access_event(
                    AccessAuditEvent(
                        event_id,
                        tenant_id,
                        ResourceKind.SOURCE,
                        "shared-id",
                        "admin",
                        "create",
                        created_at=since,
                    )
                )

        path = "/v1/workspace/admin/data/governance/access-events"
        admin = {"X-Tenant-ID": "org", "X-User-ID": "admin"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            self.assertEqual(401, (await client.get(path)).status_code)
            member = await client.get(path, headers={**admin, "X-User-ID": "member"})
            self.assertEqual(403, member.status_code)
            first = await client.get(path, headers=admin)
            self.assertEqual(200, first.status_code, first.text)
            page = first.json()
            self.assertEqual(event_ids[:0:-1], [item["id"] for item in page["items"]])
            last = await client.get(
                path, headers=admin, params={"before": page["next_cursor"]}
            )
            self.assertEqual(200, last.status_code, last.text)
            self.assertEqual(
                [event_ids[0]], [item["id"] for item in last.json()["items"]]
            )
            self.assertIsNone(last.json()["next_cursor"])
            foreign = await client.get(path, headers={**admin, "X-Tenant-ID": "other"})
            self.assertEqual(200, foreign.status_code, foreign.text)
            self.assertEqual(
                ["foreign-event"], [item["id"] for item in foreign.json()["items"]]
            )

    async def test_persisted_policy_real_processing_safe_audit_and_tenant_isolation(
        self,
    ):
        with ExitStack() as cleanup:
            directory = cleanup.enter_context(tempfile.TemporaryDirectory())
            app = create_app(
                AppSettings(
                    database_path=str(Path(directory) / "governance.db"),
                    auth_mode="header",
                    auth_secret="governance-fixture-key",
                    workspace_admins=frozenset({("org", "admin"), ("other", "admin")}),
                ),
                business_runtime=BusinessRuntime(CapabilityExecutor([])),
            )
            cleanup.callback(app.state.platform.database.close)
            owner = {"X-Tenant-ID": "org", "X-User-ID": "admin"}
            other = {"X-Tenant-ID": "other", "X-User-ID": "admin"}
            member = {"X-Tenant-ID": "org", "X-User-ID": "member"}
            path = "/v1/workspace/admin/data/governance"
            sample = (
                "GOVERNANCE-FIXTURE. "
                + "Synthetic description for a safe acceptance document. " * 18
                + "\nkey sk-SyntheticOnlyGovernance123456789\nemail synthetic@example.invalid\nphone 13800000000\nnumber 6222000000000000\n"
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                initial = await client.get(path, headers=owner)
                self.assertEqual(0, initial.json()["policy"]["revision"])
                for method in (client.get, client.put):
                    kwargs = (
                        {
                            "json": {
                                "revision": 0,
                                "mask_credentials": True,
                                "mask_bank": True,
                            }
                        }
                        if method == client.put
                        else {}
                    )
                    forbidden = await method(path, headers=member, **kwargs)
                    self.assertEqual(403, forbidden.status_code, forbidden.text)
                payload = {"revision": 0, "mask_credentials": True, "mask_bank": True}
                saved = await client.put(path, headers=owner, json=payload)
                self.assertEqual(200, saved.status_code, saved.text)
                self.assertEqual(1, saved.json()["policy"]["revision"])
                self.assertEqual("admin", saved.json()["audit"][0]["actor_id"])
                self.assertEqual(
                    409,
                    (await client.put(path, headers=owner, json=payload)).status_code,
                )
                self.assertEqual(
                    422,
                    (
                        await client.put(
                            path, headers=owner, json={**payload, "redact_pii": False}
                        )
                    ).status_code,
                )
                self.assertEqual(
                    0,
                    (await client.get(path, headers=other)).json()["policy"][
                        "revision"
                    ],
                )
                other_preview = await client.post(
                    "/v1/workspace/admin/data/clean",
                    headers=other,
                    json={"text": sample},
                )
                self.assertIn(
                    "sk-SyntheticOnlyGovernance123456789", other_preview.json()["text"]
                )
                preview = await client.post(
                    "/v1/workspace/admin/data/clean",
                    headers=owner,
                    json={"text": sample},
                )
                self.assertEqual(200, preview.status_code, preview.text)
                self.assertNotIn(
                    "sk-SyntheticOnlyGovernance123456789", preview.json()["text"]
                )
                self.assertNotIn("13800000000", preview.json()["text"])
                self.assertNotIn("synthetic@example.invalid", preview.json()["text"])
                self.assertNotIn("6222000000000000", preview.json()["text"])
                self.assertIn(
                    "governance-1", preview.json()["report"]["policy_version"]
                )
                self.assertNotIn("sk-Synthetic", str(preview.json()["report"]))
                source = (
                    await client.post(
                        "/v1/data/sources",
                        headers=owner,
                        json={"name": "Governance fixture", "kind": "file"},
                    )
                ).json()
                uploaded = await client.post(
                    "/v1/data/documents/file",
                    headers={**owner, "Content-Type": "text/plain"},
                    params={
                        "source_id": source["id"],
                        "document_key": "governance-proof",
                        "name": "governance.txt",
                    },
                    content=sample.encode(),
                )
                self.assertEqual(202, uploaded.status_code, uploaded.text)
                doc = uploaded.json()["version"]["id"]
                processed = await client.post(
                    f"/v1/data/documents/{doc}/process",
                    headers=owner,
                    json={"job_id": uploaded.json()["job_id"]},
                )
                self.assertEqual(200, processed.status_code, processed.text)
                self.assertEqual("published", processed.json()["status"])
                self.assertNotIn(
                    "sk-SyntheticOnlyGovernance123456789",
                    processed.json()["cleaned_text"],
                )
                self.assertNotIn("6222000000000000", processed.json()["cleaned_text"])
                version = app.state.platform.data_service.get_version(
                    Principal("org", "admin"), doc
                )
                original = app.state.platform.data_service.originals.resolve(
                    "org", version.raw_object_id
                )
                self.assertIn(sample.encode(), [original.content])
                events = await client.get(path + "/access-events", headers=owner)
                self.assertEqual(200, events.status_code, events.text)
                self.assertTrue(events.json()["items"])
                self.assertEqual(
                    [],
                    (await client.get(path + "/access-events", headers=other)).json()[
                        "items"
                    ],
                )
                self.assertEqual(
                    403,
                    (
                        await client.get(path + "/access-events", headers=member)
                    ).status_code,
                )
                database = app.state.platform.database
                reopened = DataGovernance(
                    database, lambda caller: caller.user_id == "admin"
                )
                self.assertEqual(1, reopened.policy("org")["revision"])

    async def test_cleaning_snapshot_is_immutable_and_rejections_retain_policy_revision(
        self,
    ):
        from agentic_rag.persistence.sqlite import SQLiteDatabase

        with ExitStack() as cleanup:
            directory = cleanup.enter_context(tempfile.TemporaryDirectory())
            database = SQLiteDatabase(Path(directory) / "snapshot.db")
            cleanup.callback(database.close)
            governance = DataGovernance(database, lambda principal: True)
            caller = Principal("org", "admin")
            cleaner = GovernedCleaner(StandardTextCleaner(), governance)
            old = cleaner.for_principal(caller)
            governance.save(caller, {"mask_credentials": True, "mask_bank": True}, 0)
            content = "Description. " * 30 + "sk-OnlySyntheticSecret123456789"
            self.assertIn("sk-OnlySynthetic", old.clean(content).text)
            current = cleaner.for_principal(caller)
            self.assertNotIn("sk-OnlySynthetic", current.clean(content).text)
            with self.assertRaises(CleaningError) as rejected:
                current.clean("sk-OnlySyntheticSecret123456789")
            self.assertIn("governance-1", rejected.exception.report.policy_version)
