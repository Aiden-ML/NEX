"""Validate workspace persistence, isolation and execution through the API."""

import asyncio
import tempfile
import unittest
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from agentic_rag.agent.service import AgentExecution
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal
from agentic_rag.persistence.organization_accounts import (
    OrganizationAccount,
    OrganizationAccountStore,
)
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.persistence.workspace import WorkspaceStore
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.workspace_schedule import ScheduleRule

BASE = "/v1/workspace"
ACCESS = f"{BASE}/access"
OWNER = Principal("tenant", "alice")
_TEST_SECRET = "workspace-test-secret-for-verification"


class WorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = str(Path(directory.name) / "test.db")
        self.agent = AsyncMock()
        self.agent.model_id = "fixture-model"
        self.agent.run_window.return_value = AgentExecution(
            "agent-chat", AgentResponse("Earlier answer"), "success"
        )
        self.agent.ask.return_value = AgentExecution(
            "agent-job", AgentResponse("Scheduled answer"), "success"
        )

    @asynccontextmanager
    async def client(self, *, bearer: bool = False):
        authenticator = HmacBearerAuthenticator(_TEST_SECRET)
        app = create_app(
            AppSettings(
                database_path=self.path,
                auth_mode="bearer" if bearer else "header",
                auth_secret=_TEST_SECRET if bearer else None,
                workspace_admins=frozenset({(OWNER.tenant_id, OWNER.user_id)}),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([]), self.agent),
        )
        if bearer:
            accounts = OrganizationAccountStore(app.state.platform.database)
            if accounts.organization_slug(OWNER.tenant_id) is None:
                # Fixed test identities still need actual organization membership.
                accounts.register(
                    OWNER.tenant_id,
                    "workspace-fixture",
                    "Workspace fixture",
                    OrganizationAccount(OWNER.user_id, OWNER.user_id, "admin"),
                    "00" * 16,
                    "00" * 32,
                )
                accounts.create_account(
                    OWNER.tenant_id,
                    OrganizationAccount("reader", "reader", "member"),
                    "00" * 16,
                    "00" * 32,
                )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                headers=(
                    {"Authorization": f"Bearer {authenticator.create_token(OWNER)}"}
                    if bearer
                    else {"X-Tenant-ID": OWNER.tenant_id, "X-User-ID": OWNER.user_id}
                ),
            ) as api,
        ):
            yield api

    async def test_chat_and_todo_persist_and_agent_receives_owned_history(self):
        async with self.client() as api:
            response = await api.post(f"{BASE}/chats", json={"title": "Chat"})
            self.assertEqual(response.status_code, 201, response.text)
            chat = f"{BASE}/chats/{response.json()['id']}"
            first = await api.post(
                f"{chat}/turns", json={"message": "Remember this fact"}
            )
            self.assertEqual(first.status_code, 201, first.text)
            self.assertEqual(first.json()["status"], "succeeded")
            todo = await api.post(f"{BASE}/todos", json={"title": "Verify facts"})
            self.assertEqual(todo.status_code, 201, todo.text)
            todo_id = todo.json()["id"]

        async with self.client() as api:
            sent = await api.post(f"{chat}/turns", json={"message": "What was said?"})
            self.assertEqual(sent.status_code, 201, sent.text)
            window, principal = self.agent.run_window.await_args.args
            self.assertEqual(principal, OWNER)
            self.assertIn("Remember this fact", window.message)
            self.assertIn("Earlier answer", window.message)
            self.assertTrue(window.message.endswith("What was said?"))
            self.agent.run_window.side_effect = CapabilityError(
                "timeout", "private details"
            )
            failed = await api.post(f"{chat}/turns", json={"message": "Try again"})
            self.assertEqual(failed.status_code, 201, failed.text)
            self.assertEqual(failed.json()["error_code"], "timeout")
            self.assertNotIn("private details", failed.text)
            page = (await api.get(f"{chat}/turns?limit=2")).json()
            self.assertEqual([item["status"] for item in page], ["failed", "succeeded"])
            peer = {"X-User-ID": "bob"}
            self.assertEqual(
                (await api.get(f"{chat}/turns", headers=peer)).status_code, 404
            )
            self.assertEqual((await api.get(f"{BASE}/todos", headers=peer)).json(), [])
            opened = await api.get(f"{BASE}/todos/{todo_id}")
            self.assertEqual(200, opened.status_code, opened.text)
            self.assertEqual("Verify facts", opened.json()["payload"]["title"])
            self.assertEqual(
                404,
                (await api.get(f"{BASE}/todos/{todo_id}", headers=peer)).status_code,
            )
            self.assertEqual(
                404,
                (
                    await api.get(
                        f"{BASE}/todos/{todo_id}", headers={"X-Tenant-ID": "other"}
                    )
                ).status_code,
            )
            updated = await api.put(
                f"{BASE}/todos/{todo_id}",
                json={"title": "Verify facts", "completed": True},
            )
            self.assertTrue(updated.json()["payload"]["completed"])
            self.assertEqual(
                (await api.delete(f"{BASE}/todos/{todo_id}")).status_code, 204
            )
            self.assertEqual((await api.get(f"{BASE}/todos")).json(), [])

    async def test_personal_settings_persist_and_affect_the_actual_chat_window(self):
        async with self.client() as api:
            initial = (await api.get(f"{BASE}/settings")).json()
            self.assertEqual(0, initial["revision"])
            initial["profile"].update(
                name="QA Alice", position="Engineer", bio="Profile1130"
            )
            initial["preferences"].update(
                language="en",
                prompt="Address me as {{Name}}.",
                agentInstructions="Instruction1130",
                memoryContent="Memory1130",
            )
            payload = {
                key: initial[key] for key in ("revision", "profile", "preferences")
            }
            saved = await api.put(f"{BASE}/settings", json=payload)
            self.assertEqual(200, saved.status_code, saved.text)
            self.assertEqual(1, saved.json()["revision"])
            self.assertEqual(
                409, (await api.put(f"{BASE}/settings", json=payload)).status_code
            )
            forbidden = {
                **payload,
                "revision": 1,
                "profile": {**payload["profile"], "role": "admin"},
            }
            self.assertEqual(
                422, (await api.put(f"{BASE}/settings", json=forbidden)).status_code
            )
            peer = (
                await api.get(f"{BASE}/settings", headers={"X-User-ID": "bob"})
            ).json()
            self.assertEqual(0, peer["revision"])
            self.assertEqual("", peer["preferences"]["agentInstructions"])

        # A newly constructed app must read the committed record, not a browser cache.
        async with self.client() as api:
            fresh = (await api.get(f"{BASE}/settings")).json()
            self.assertEqual("QA Alice", fresh["profile"]["name"])
            chat = (
                await api.post(f"{BASE}/chats", json={"title": "Profile variables"})
            ).json()
            result = await api.post(
                f"{BASE}/chats/{chat['id']}/turns",
                json={
                    "message": "{{Username}} / {{Name}} / {{Position}} / {{Bio}} / {{Unknown}}",
                },
            )
            self.assertEqual(201, result.status_code, result.text)
            window = self.agent.run_window.await_args.args[0]
            self.assertIn(
                "alice / QA Alice / Engineer / Profile1130 / {{Unknown}}",
                window.message,
            )
            for value in ("Address me as QA Alice.", "Instruction1130", "Memory1130"):
                self.assertIn(value, window.instruction)

    async def test_member_profiles_expose_only_same_organization_display_fields(self):
        async with self.client(bearer=True) as api:
            settings = (await api.get(f"{BASE}/settings")).json()
            settings["profile"].update(
                name="QA Alice", position="Engineer", bio="Public1130"
            )
            settings["preferences"].update(
                memoryContent="Private1130", prompt="Private prompt"
            )
            saved = await api.put(
                f"{BASE}/settings",
                json={
                    key: settings[key] for key in ("revision", "profile", "preferences")
                },
            )
            self.assertEqual(200, saved.status_code, saved.text)
            roster = (await api.get(f"{BASE}/member-profiles")).json()
            self.assertEqual({"alice", "reader"}, {row["id"] for row in roster})
            owner = next(row for row in roster if row["id"] == "alice")
            self.assertEqual("Engineer", owner["position"])
            self.assertEqual("Public1130", owner["bio"])
            self.assertNotIn("Private1130", str(roster))
            self.assertNotIn("preferences", owner)

    async def test_analytics_query_parameters_accept_browser_strings_and_enforce_admin_scope(
        self,
    ):
        async with self.client(bearer=True) as api:
            for days in (7, 30, 90):
                response = await api.get(
                    f"{BASE}/admin/analytics?days={days}&timezone=Asia%2FShanghai"
                )
                self.assertEqual(200, response.status_code, response.text)
                self.assertEqual(days, len(response.json()["daily"]))
            for query in ("days=31", "timezone=invalid", "user_id=outsider"):
                self.assertIn(
                    (await api.get(f"{BASE}/admin/analytics?{query}")).status_code,
                    (400, 422),
                )
            reader = {
                "Authorization": "Bearer "
                + HmacBearerAuthenticator(_TEST_SECRET).create_token(
                    Principal("tenant", "reader")
                )
            }
            self.assertEqual(
                403,
                (
                    await api.get(f"{BASE}/admin/analytics?days=30", headers=reader)
                ).status_code,
            )

    async def test_running_chat_rejects_overlapping_turn(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def hold(*_):
            entered.set()
            await release.wait()
            return AgentExecution("agent-chat", AgentResponse("Done"), "success")

        self.agent.run_window.side_effect = hold
        async with self.client() as api:
            response = await api.post(f"{BASE}/chats", json={"title": "Busy"})
            turns = f"{BASE}/chats/{response.json()['id']}/turns"
            first = asyncio.create_task(api.post(turns, json={"message": "first"}))
            try:
                await asyncio.wait_for(entered.wait(), 3)
                other = await api.post(turns, json={"message": "second"})
                self.assertEqual(other.status_code, 409)
            finally:
                release.set()
                complete = await first
            self.assertEqual(complete.json()["status"], "succeeded")
            self.assertEqual(len((await api.get(turns)).json()), 1)

    async def test_stop_cancels_only_owned_running_reply_and_releases_next_turn(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def hold(*_):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        self.agent.run_window.side_effect = hold
        async with self.client() as api:
            chat = (
                await api.post(f"{BASE}/chats", json={"title": "Stop fixture"})
            ).json()
            path = f"{BASE}/chats/{chat['id']}"
            first = asyncio.create_task(
                api.post(f"{path}/turns", json={"message": "Long reply"})
            )
            await asyncio.wait_for(entered.wait(), 3)
            self.assertEqual(
                404,
                (
                    await api.post(f"{path}/stop", headers={"X-User-ID": "bob"})
                ).status_code,
            )
            self.assertFalse(cancelled.is_set())
            self.assertTrue((await api.post(f"{path}/stop")).json()["requested"])
            stopped = await asyncio.wait_for(first, 3)
            self.assertEqual("cancelled", stopped.json()["error_code"])
            self.assertTrue(cancelled.is_set())
            self.agent.run_window.side_effect = None
            next_turn = await api.post(f"{path}/turns", json={"message": "Next reply"})
            self.assertEqual("succeeded", next_turn.json()["status"])
            self.assertFalse((await api.post(f"{path}/stop")).json()["requested"])

    async def test_chat_files_and_selected_documents_are_scoped_and_citable(self):
        async with self.client() as api:

            async def create_chat(headers=None):
                response = await api.post(
                    f"{BASE}/chats", headers=headers, json={"title": "Refs"}
                )
                self.assertEqual(response.status_code, 201, response.text)
                return f"{BASE}/chats/{response.json()['id']}"

            mine = await create_chat()
            peer_headers = {"X-User-ID": "bob"}
            peer = await create_chat(peer_headers)
            original = (
                b"Fixture paragraph with background, workflow, responsibilities, "
                b"authorized purposes and contact employee@example.invalid."
            )
            upload = await api.post(
                f"{mine}/attachments?name=fixture.txt",
                content=original,
                headers={"Content-Type": "text/plain"},
            )
            self.assertEqual(upload.status_code, 201, upload.text)
            file_id = upload.json()["id"]
            downloaded = await api.get(f"{mine}/attachments/{file_id}")
            self.assertEqual(downloaded.content, original)
            self.assertIn("attachment;", downloaded.headers["Content-Disposition"])
            denied = await api.post(
                f"{peer}/turns",
                headers=peer_headers,
                json={"attachment_ids": [file_id]},
            )
            self.assertEqual(denied.status_code, 404)
            attached = await api.post(
                f"{mine}/turns", json={"attachment_ids": [file_id]}
            )
            self.assertEqual(attached.status_code, 201, attached.text)
            window = self.agent.run_window.await_args.args[0]
            self.assertEqual(window.evidence[0].id, file_id)
            self.assertIn("[REDACTED_EMAIL]", window.message)
            self.assertNotIn("employee@example.invalid", window.message)

            source = await api.post(
                "/v1/data/sources", json={"name": "Docs", "kind": "file"}
            )
            intake = await api.post(
                "/v1/data/documents/text",
                json={
                    "source_id": source.json()["id"],
                    "document_key": "policy",
                    "name": "policy.txt",
                    "text": "Selected document evidence.",
                },
            )
            version = intake.json()["version"]["id"]
            resource = f"/v1/data/documents/{version}"
            processed = await api.post(
                f"{resource}/process", json={"job_id": intake.json()["job_id"]}
            )
            self.assertEqual(processed.status_code, 200, processed.text)
            listed = (await api.get(f"{BASE}/reference-documents")).json()["items"]
            self.assertEqual([item["id"] for item in listed], [version])
            share = await api.put(
                f"{resource}/permissions/bob", json={"role": "reader"}
            )
            self.assertEqual(share.status_code, 204, share.text)
            request = {"message": "Summarize", "document_version_ids": [version]}
            allowed = await api.post(
                f"{peer}/turns", headers=peer_headers, json=request
            )
            self.assertEqual(allowed.status_code, 201, allowed.text)
            self.assertEqual(
                self.agent.run_window.await_args.args[0].evidence[0].id, version
            )
            self.assertEqual(
                (await api.delete(f"{resource}/permissions/bob")).status_code, 204
            )
            revoked = await api.post(
                f"{peer}/turns", headers=peer_headers, json=request
            )
            self.assertIn(revoked.status_code, (403, 404))
            self.assertEqual(
                len((await api.get(f"{peer}/turns", headers=peer_headers)).json()), 1
            )

    async def test_enterprise_approval_controls_catalog_and_future_chat_references(
        self,
    ):
        authenticator = HmacBearerAuthenticator(_TEST_SECRET)
        reader = {
            "Authorization": "Bearer "
            + authenticator.create_token(Principal("tenant", "reader"))
        }
        outsider = {
            "Authorization": "Bearer "
            + authenticator.create_token(Principal("other", "reader"))
        }
        async with self.client(bearer=True) as api:

            async def create_source(name, kind, *, listed=True):
                created = await api.post(
                    "/v1/data/sources",
                    json={
                        "name": name,
                        "kind": kind,
                        "endpoint": "https://database.invalid",
                        "metadata": {"internal": "config"},
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                source_id = created.json()["id"]
                if listed:
                    enrolled = await api.put(f"{ACCESS}/sources/{source_id}")
                    self.assertEqual(enrolled.status_code, 204, enrolled.text)
                return source_id

            knowledge = await create_source("Company policy", "file")
            database = await create_source("Finance database", "database")
            private = await create_source("Personal source", "file", listed=False)
            available = await api.get(f"{ACCESS}/sources", headers=reader)
            self.assertEqual(
                {(item["id"], item["category"]) for item in available.json()},
                {(knowledge, "knowledge"), (database, "databases")},
            )
            self.assertEqual(
                (await api.get(f"{ACCESS}/sources", headers=outsider)).json(), []
            )
            self.assertEqual(
                (
                    await api.post(
                        f"{ACCESS}/requests",
                        headers=reader,
                        json={"source_ids": [private], "reason": "Out of scope"},
                    )
                ).status_code,
                404,
            )

            intake = await api.post(
                "/v1/data/documents/text",
                json={
                    "source_id": database,
                    "document_key": "finance-snapshot",
                    "name": "Finance snapshot",
                    "text": "Statement of approved financial figures.",
                },
            )
            self.assertEqual(intake.status_code, 202, intake.text)
            version = intake.json()["version"]["id"]
            processed = await api.post(
                f"/v1/data/documents/{version}/process",
                json={"job_id": intake.json()["job_id"]},
            )
            self.assertEqual(processed.status_code, 200, processed.text)
            chat = (
                await api.post(
                    f"{BASE}/chats", headers=reader, json={"title": "Finance"}
                )
            ).json()["id"]
            turn_path = f"{BASE}/chats/{chat}/turns"
            documents_path = f"{BASE}/reference-documents?source_id={database}"
            turn = {"message": "Summarize", "document_version_ids": [version]}
            self.assertEqual(
                (await api.get(documents_path, headers=reader)).json()["items"], []
            )
            self.assertIn(
                (await api.post(turn_path, headers=reader, json=turn)).status_code,
                (403, 404),
            )

            application = await api.post(
                f"{ACCESS}/requests",
                headers=reader,
                json={
                    "source_ids": [knowledge, database],
                    "reason": "Quarterly review",
                },
            )
            self.assertEqual(application.status_code, 201, application.text)
            request_id = application.json()["id"]
            request_path = f"{ACCESS}/requests/{request_id}"
            decision_path = f"{request_path}/decision"
            self.assertEqual(
                (await api.get(request_path, headers=outsider)).status_code, 404
            )
            self.assertEqual(
                (
                    await api.get(f"{ACCESS}/requests?inbox=true", headers=reader)
                ).status_code,
                403,
            )
            self.assertEqual(
                (await api.get(f"{ACCESS}/requests?inbox=true")).json()[0]["status"],
                "pending",
            )
            partial = {
                "status": "partial",
                "granted_source_ids": [database],
                "note": "Finance only",
            }
            self.assertEqual(
                (
                    await api.post(decision_path, headers=reader, json=partial)
                ).status_code,
                403,
            )
            unwanted = await api.post(
                decision_path, json={**partial, "granted_source_ids": [private]}
            )
            self.assertEqual(unwanted.status_code, 400)
            decision = await api.post(decision_path, json=partial)
            self.assertEqual(decision.status_code, 200, decision.text)
            self.assertEqual(decision.json()["reviewer_id"], OWNER.user_id)
            self.assertEqual(decision.json()["granted_source_ids"], [database])
            self.assertEqual(
                (await api.post(decision_path, json=partial)).json(), decision.json()
            )
            self.assertEqual(
                (
                    await api.post(decision_path, json={"status": "approved"})
                ).status_code,
                409,
            )

            (source,) = (await api.get("/v1/data/sources", headers=reader)).json()
            self.assertEqual(
                (
                    source["id"],
                    source["read_only"],
                    source["endpoint"],
                    source["metadata"],
                ),
                (database, True, None, {}),
            )
            write = await api.post(
                "/v1/data/documents/text",
                headers=reader,
                json={
                    "source_id": database,
                    "document_key": "unauthorized",
                    "name": "No write",
                    "text": "Write attempt.",
                },
            )
            self.assertEqual(write.status_code, 403)
            self.assertEqual(
                (await api.get(documents_path, headers=reader)).json()["items"][0][
                    "id"
                ],
                version,
            )
            allowed = await api.post(turn_path, headers=reader, json=turn)
            self.assertEqual(allowed.status_code, 201, allowed.text)
            self.assertEqual(
                self.agent.run_window.await_args.args[0].evidence[0].id, version
            )
            revoked = await api.delete(f"{ACCESS}/sources/{database}/approvals/reader")
            self.assertEqual(revoked.status_code, 204, revoked.text)
            self.assertEqual(
                (await api.post(decision_path, json=partial)).json(),
                {**decision.json(), "active_granted_source_ids": []},
            )
            self.assertEqual(
                (await api.get(documents_path, headers=reader)).json()["items"], []
            )
            self.assertIn(
                (await api.post(turn_path, headers=reader, json=turn)).status_code,
                (403, 404),
            )
            self.assertEqual(len((await api.get(turn_path, headers=reader)).json()), 1)

        async with self.client(bearer=True) as api:
            self.assertEqual(
                (await api.get(request_path, headers=reader)).json(),
                {**decision.json(), "active_granted_source_ids": []},
            )
            self.assertEqual(
                (await api.get("/v1/data/sources", headers=reader)).json(), []
            )

    async def test_role_updates_revoke_derived_access_without_touching_direct_grants(
        self,
    ):
        auth = HmacBearerAuthenticator(_TEST_SECRET)
        reader = {
            "Authorization": "Bearer "
            + auth.create_token(Principal("tenant", "reader"))
        }
        async with self.client(bearer=True) as api:
            first = (
                await api.post(
                    "/v1/data/sources", json={"name": "Policies", "kind": "file"}
                )
            ).json()["id"]
            second = (
                await api.post(
                    "/v1/data/sources", json={"name": "Finance", "kind": "database"}
                )
            ).json()["id"]
            for source_id in (first, second):
                self.assertEqual(
                    (await api.put(f"{ACCESS}/sources/{source_id}")).status_code, 204
                )
            role_input = {"name": "Staff", "source_ids": [first]}
            self.assertEqual(
                (
                    await api.post(f"{ACCESS}/roles", headers=reader, json=role_input)
                ).status_code,
                403,
            )
            role = await api.post(f"{ACCESS}/roles", json=role_input)
            self.assertEqual(role.status_code, 201, role.text)
            role_id = role.json()["id"]
            self.assertEqual((await api.get(f"{ACCESS}/roles")).json(), [role.json()])
            assignment = await api.put(
                f"{ACCESS}/members/reader/role", json={"role_id": role_id}
            )
            self.assertEqual(assignment.status_code, 200, assignment.text)
            self.assertEqual(
                (await api.get(f"{ACCESS}/members")).json(), [assignment.json()]
            )

            async def visible():
                return {
                    item["id"]
                    for item in (
                        await api.get("/v1/data/sources", headers=reader)
                    ).json()
                }

            self.assertEqual(await visible(), {first})
            explicit = f"/v1/data/sources/{first}/permissions/reader"
            self.assertEqual(
                (await api.put(explicit, json={"role": "editor"})).status_code, 204
            )
            update = await api.put(
                f"{ACCESS}/roles/{role_id}", json={**role_input, "source_ids": [second]}
            )
            self.assertEqual(update.status_code, 200, update.text)
            self.assertEqual(await visible(), {first, second})
            self.assertEqual(
                (await api.delete(f"{ACCESS}/sources/{second}")).status_code, 204
            )
            self.assertEqual(
                (await api.put(f"{ACCESS}/sources/{second}")).status_code, 204
            )
            self.assertEqual(await visible(), {first})
            self.assertEqual(
                (await api.delete(f"{ACCESS}/roles/{role_id}")).status_code, 204
            )
            self.assertEqual((await api.get(f"{ACCESS}/members")).json(), [])
            self.assertEqual(await visible(), {first})
            self.assertEqual((await api.delete(explicit)).status_code, 204)
            self.assertEqual(await visible(), set())

    async def test_custom_override_and_later_approval_change_real_access_immediately(
        self,
    ):
        reader = {
            "Authorization": "Bearer "
            + HmacBearerAuthenticator(_TEST_SECRET).create_token(
                Principal("tenant", "reader")
            )
        }
        async with self.client(bearer=True) as api:
            source = (
                await api.post(
                    "/v1/data/sources",
                    json={"name": "Override fixture", "kind": "file"},
                )
            ).json()["id"]
            self.assertEqual(
                204, (await api.put(f"{ACCESS}/sources/{source}")).status_code
            )
            role = (
                await api.post(
                    f"{ACCESS}/roles", json={"name": "Staff", "source_ids": [source]}
                )
            ).json()["id"]
            await api.put(f"{ACCESS}/members/reader/role", json={"role_id": role})
            overrides = f"{ACCESS}/members/reader/overrides"
            self.assertEqual([], (await api.get(overrides)).json())

            async def visible():
                return {
                    row["id"]
                    for row in (
                        await api.get("/v1/data/sources", headers=reader)
                    ).json()
                }

            self.assertIn(source, await visible())
            self.assertEqual(
                403,
                (
                    await api.put(
                        overrides,
                        headers=reader,
                        json={"changes": [{"source_id": source, "mode": "allow"}]},
                    )
                ).status_code,
            )
            for mode, allowed in [("deny", False), ("inherit", True), ("allow", True)]:
                saved = await api.put(
                    overrides, json={"changes": [{"source_id": source, "mode": mode}]}
                )
                self.assertEqual(200, saved.status_code, saved.text)
                self.assertEqual(allowed, source in await visible())
            await api.put(
                f"{ACCESS}/roles/{role}", json={"name": "Staff", "source_ids": []}
            )
            self.assertIn(
                source, await visible()
            )  # Explicit allow survives a role edit.
            await api.put(
                overrides, json={"changes": [{"source_id": source, "mode": "deny"}]}
            )
            self.assertNotIn(source, await visible())
            request = (
                await api.post(
                    f"{ACCESS}/requests",
                    headers=reader,
                    json={"source_ids": [source], "reason": "Restore approved access"},
                )
            ).json()
            decision = await api.post(
                f"{ACCESS}/requests/{request['id']}/decision",
                json={"status": "approved"},
            )
            self.assertEqual(200, decision.status_code, decision.text)
            self.assertIn(source, await visible())
            self.assertEqual(
                [], (await api.get(overrides)).json()
            )  # The approval supersedes an old denial atomically.

    async def test_cleaning_console_uses_actual_worker_and_requires_admin(self):
        async with self.client(bearer=True) as api:
            configuration = await api.get(f"{BASE}/admin/data/runtime")
            self.assertEqual(configuration.status_code, 200)
            self.assertEqual(configuration.json()["cleaning_backend"], "standard")
            sample = (
                "Report   Amount：４８０\nContact qa@example.com\n"
                + "Synthetic document text. " * 20
            )
            cleaned = await api.post(f"{BASE}/admin/data/clean", json={"text": sample})
            self.assertEqual(cleaned.status_code, 200, cleaned.text)
            self.assertIn("480", cleaned.json()["text"])
            self.assertNotIn("qa@example.com", cleaned.json()["text"])
            self.assertIn("[REDACTED_EMAIL]", cleaned.json()["text"])
            self.assertGreater(cleaned.json()["report"]["redacted_chars"], 0)
            self.assertEqual(
                (
                    await api.post(
                        f"{BASE}/admin/data/clean", json={"text": "x" * 20001}
                    )
                ).status_code,
                422,
            )
            api.headers["Authorization"] = "Bearer " + HmacBearerAuthenticator(
                _TEST_SECRET
            ).create_token(Principal(OWNER.tenant_id, "reader"))
            self.assertEqual(
                (
                    await api.post(f"{BASE}/admin/data/clean", json={"text": sample})
                ).status_code,
                403,
            )
            self.assertEqual(
                (await api.get(f"{BASE}/admin/data/runtime")).status_code, 403
            )

    async def test_signed_session_and_dashboard_counts_use_actual_scoped_records(self):
        async with self.client(bearer=True) as api:
            profile = await api.get("/v1/session")
            self.assertEqual(profile.json()["role"], "admin")
            self.assertEqual(profile.json()["user_id"], OWNER.user_id)
            source = await api.post(
                "/v1/data/sources", json={"name": "Source", "kind": "file"}
            )
            self.assertEqual(source.status_code, 201, source.text)
            data = await api.get(f"{BASE}/admin/data")
            self.assertEqual(data.json()["source_counts"], {"file": 1})
            dataset = await api.post(
                "/v1/evaluations/datasets", json={"name": "Dataset", "version": 1}
            )
            self.assertEqual(dataset.status_code, 201, dataset.text)
            dataset_path = f"/v1/evaluations/datasets/{dataset.json()['id']}"
            case = await api.post(
                f"{dataset_path}/cases",
                json={
                    "prompt": "What is the backup result?",
                    "expected_status": "partial",
                },
            )
            self.assertEqual(case.status_code, 201, case.text)
            self.agent.ask.return_value = AgentExecution(
                "agent-eval", AgentResponse("Backup source was used"), "partial"
            )
            run = await api.post(
                f"{dataset_path}/execute",
                json={
                    "target_version": "candidate",
                    "gate": {
                        "name": "fallback",
                        "minimums": {"expected_status_match": 1},
                    },
                },
            )
            self.assertEqual(run.status_code, 201, run.text)
            self.assertTrue(run.json()["passed"])
            overview = await api.get(f"{BASE}/admin/evaluations")
            self.assertEqual(
                (overview.json()["dataset_count"], overview.json()["passed_count"]),
                (1, 1),
            )

            member = HmacBearerAuthenticator(_TEST_SECRET).create_token(
                Principal("tenant", "bob")
            )
            headers = {
                "Authorization": f"Bearer {member}",
                "X-User-ID": "alice",
                "X-Role": "admin",
            }
            self.assertEqual(
                (await api.get("/v1/session", headers=headers)).json()["role"], "member"
            )
            self.assertEqual(
                (await api.get(f"{BASE}/admin/data", headers=headers)).status_code, 403
            )
            self.assertEqual(
                (await api.get("/v1/evaluations/runs", headers=headers)).status_code,
                403,
            )

    async def test_scheduler_executes_persisted_due_task_once_across_two_workers(self):
        async with self.client() as api:
            due = datetime.now(UTC) + timedelta(seconds=4)
            response = await api.post(
                f"{BASE}/automations",
                json={
                    "name": "Scheduled task",
                    "prompt": "Run my report",
                    "schedule": {
                        "frequency": "once",
                        "date": due.date().isoformat(),
                        "time": due.time().isoformat(),
                        "timezone": "UTC",
                    },
                },
            )
            self.assertEqual(response.status_code, 201, response.text)
            automation_id = response.json()["id"]
        async with self.client() as writer, self.client() as peer:
            path = f"{BASE}/automations/{automation_id}/runs"
            deadline = asyncio.get_running_loop().time() + 10
            history = []
            while asyncio.get_running_loop().time() < deadline:
                history = (await writer.get(path)).json()
                if history and history[0]["status"] == "succeeded":
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["status"], "succeeded")
            self.assertEqual(
                history[0]["result"]["response"]["answer"], "Scheduled answer"
            )
            completed_record = (await writer.get(f"{BASE}/automations")).json()[0]
            self.assertIsNone(completed_record["next_due"])
            self.assertFalse(completed_record["payload"]["enabled"])
            foreign = await peer.get(path, headers={"X-Tenant-ID": "second-tenant"})
            self.assertEqual(foreign.status_code, 404)
            self.agent.ask.assert_awaited_once_with("Run my report", OWNER)


class ScheduleRuleTests(unittest.TestCase):
    def test_month_end_and_timezone_are_evaluated_in_local_calendar(self):
        after = datetime(2026, 2, 27, 12, tzinfo=UTC).timestamp()
        month_end = ScheduleRule(
            frequency="monthly",
            timezone="Asia/Shanghai",
            month_day="last",
        )
        self.assertEqual(
            month_end.next_due(after), datetime(2026, 2, 28, 1, tzinfo=UTC).timestamp()
        )
        friday = datetime(2026, 2, 27, 10, tzinfo=UTC).timestamp()
        weekdays = ScheduleRule(frequency="weekdays", timezone="Asia/Shanghai")
        self.assertEqual(
            weekdays.next_due(friday), datetime(2026, 3, 2, 1, tzinfo=UTC).timestamp()
        )

    def test_expired_attempt_is_marked_interrupted_without_replay(self):
        database = SQLiteDatabase(":memory:")
        self.addCleanup(database.close)
        store = WorkspaceStore(database)
        with patch("agentic_rag.persistence.workspace.time", return_value=100):
            item = store.create(OWNER, "automation", {"enabled": True}, next_due=100)
            attempt = store.reserve(
                OWNER,
                "automation",
                item.id,
                "Do work",
                lease_seconds=5,
                schedule=item,
            )
        with patch("agentic_rag.persistence.workspace.time", return_value=106):
            principal, expired = store.due(now=106)[0]
            store.recover(principal, expired)
            self.assertEqual(store.due(now=106), [])
        history = store.runs(OWNER, "automation", item.id, offset=0, limit=10)
        self.assertEqual(
            [(run.id, run.status) for run in history], [(attempt, "interrupted")]
        )
