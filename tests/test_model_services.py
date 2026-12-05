"""Exercise model persistence, permissions and actual HTTP protocol against a synthetic provider.

The local fixture is not an AI model and never counts as real-model acceptance.
"""

import json
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx

from agentic_rag.agent.service import AgentExecution, AgentService
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal, ToolTrace
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.persistence.workspace import WorkspaceStore
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.models import ModelServices
from agentic_rag.runtime.workspace import WorkspaceService

BASE = "/v1/workspace/models"
SECRET = "isolated-model-settings-test-secret"
TEST_KEY = "synthetic-provider-secret-do-not-return"


class ModelServicesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = str(Path(directory.name) / "models.db")
        self.calls = []
        calls = self.calls

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                calls.append(
                    ("GET", self.path, self.headers.get("Authorization"), None)
                )
                self.respond(200, {"data": [{"id": "fixture-a"}, {"id": "fixture-b"}]})

            def do_POST(self):
                payload = json.loads(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                calls.append(
                    ("POST", self.path, self.headers.get("Authorization"), payload)
                )
                if payload["model"] == "failing-fixture":
                    self.respond(401, {"error": TEST_KEY})
                elif payload["model"] == "invalid-fixture":
                    self.respond(200, [])
                else:
                    self.respond(
                        200,
                        {
                            "model": payload["model"],
                            "choices": [{"message": {"content": "fixture-ok"}}],
                        },
                    )

        server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.endpoint = f"http://127.0.0.1:{server.server_port}/v1"
        self.app = create_app(
            AppSettings(
                database_path=self.path,
                auth_mode="header",
                auth_secret=SECRET,
                workspace_admins=frozenset({("org", "admin")}),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        self.addCleanup(self.app.state.platform.database.close)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)
        self.fields = {
            "name": "Fixture model",
            "base_url": self.endpoint,
            "model": "fixture-a",
            "api_key": TEST_KEY,
            "scope": "personal",
            "enabled": True,
            "recipients": [],
            "extra_body": {},
            "max_tokens": 512,
        }

    def caller(self, user="admin", tenant="org"):
        return {"X-Tenant-ID": tenant, "X-User-ID": user}

    async def create(self, user="admin", **changes):
        response = await self.client.post(
            BASE, headers=self.caller(user), json={**self.fields, **changes}
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertNotIn(TEST_KEY, response.text)
        return response.json()

    async def test_evaluation_tasks_persist_receipts_pause_and_claim_schedules_once(
        self,
    ):
        from agentic_rag.runtime.evaluation_runner import EvaluationRunner
        from agentic_rag.runtime.evaluation_tasks import EvaluationTasks
        from agentic_rag.runtime.workspace_notices import WorkspaceNotices

        model = await self.create()
        dataset = (
            await self.client.post(
                "/v1/evaluations/datasets",
                headers=self.caller(),
                json={"name": "Task dataset", "version": 1},
            )
        ).json()
        await self.client.post(
            f"/v1/evaluations/datasets/{dataset['id']}/cases",
            headers=self.caller(),
            json={"prompt": "480 times 1", "expected_answer": "480"},
        )
        payload = {
            "name": "Stored task",
            "dataset_id": dataset["id"],
            "execution": {
                "target_version": "task-fixture-v1",
                "model_connection_id": model["id"],
            },
            "schedule": None,
            "enabled": True,
        }
        task = await self.client.post(
            "/v1/evaluations/tasks", headers=self.caller(), json=payload
        )
        self.assertEqual(task.status_code, 201, task.text)
        path = "/v1/evaluations/tasks/" + task.json()["id"]
        observed = []

        async def execute(agent, window, principal):
            observed.append((agent.model_id, principal.user_id))
            return AgentExecution("task-fixture", AgentResponse("480"), "success")

        with patch.object(AgentService, "run_window", execute):
            attempt = await self.client.post(
                path + "/execute", headers=self.caller(), json={}
            )
            self.assertEqual(attempt.status_code, 200, attempt.text)
            self.assertEqual(attempt.json()["status"], "succeeded")
            self.assertTrue(attempt.json()["evaluation_run_id"])
            self.assertEqual(
                len(
                    (
                        await self.client.get(path + "/attempts", headers=self.caller())
                    ).json()
                ),
                1,
            )
            await self.client.put(
                path + "/enabled", headers=self.caller(), json={"enabled": False}
            )
            self.assertEqual(
                (
                    await self.client.post(
                        path + "/execute", headers=self.caller(), json={}
                    )
                ).status_code,
                403,
            )
            moment = datetime.now(UTC) - timedelta(seconds=5)
            schedule = {
                "frequency": "once",
                "timezone": "UTC",
                "date": moment.date().isoformat(),
                "time": moment.time().replace(tzinfo=None).isoformat(),
            }
            service = EvaluationTasks(
                self.app.state.platform.database,
                EvaluationRunner(
                    self.app.state.platform.evaluation_service,
                    BusinessRuntime(CapabilityExecutor([])),
                    self.app.state.model_services,
                ),
                lambda caller: caller == Principal("org", "admin"),
                WorkspaceNotices(self.app.state.platform.database),
            )
            due = moment.timestamp()
            scheduled = {
                **payload,
                "execution": {
                    **payload["execution"],
                    "prompt_preset_id": None,
                    "gate_preset_id": None,
                },
                "schedule": schedule,
            }
            self.app.state.platform.database.execute(
                "UPDATE evaluation_tasks SET enabled=1,payload=?,next_due=? WHERE id=?",
                (json.dumps(scheduled), due, task.json()["id"]),
            )
            first = await service.execute(
                Principal("org", "admin"), task.json()["id"], scheduled_due=due
            )
            self.assertEqual(first["status"], "succeeded")
            self.assertIsNone(
                await service.execute(
                    Principal("org", "admin"), task.json()["id"], scheduled_due=due
                )
            )
        self.assertEqual(observed, [("fixture-a", "admin"), ("fixture-a", "admin")])
        self.assertEqual(
            (
                await self.client.get(
                    path + "/attempts", headers=self.caller("employee")
                )
            ).status_code,
            403,
        )

    async def test_evaluation_presets_are_applied_versioned_scoped_and_disableable(
        self,
    ):
        model = await self.create()
        await self.client.put(
            f"{BASE}/selection", headers=self.caller(), json={"model_id": model["id"]}
        )
        preset_base = "/v1/evaluations/presets"
        prompt_fields = {
            "name": "Actual instruction",
            "version": 1,
            "instruction": "Add PRESET-FIXTURE after the numeric answer",
        }
        prompt = await self.client.post(
            preset_base + "/prompt", headers=self.caller(), json=prompt_fields
        )
        self.assertEqual(prompt.status_code, 201, prompt.text)
        self.assertEqual(
            (
                await self.client.post(
                    preset_base + "/prompt", headers=self.caller(), json=prompt_fields
                )
            ).status_code,
            400,
        )
        gate = await self.client.post(
            preset_base + "/gate",
            headers=self.caller(),
            json={"name": "Correctness", "version": 1, "minimums": {"correctness": 1}},
        )
        self.assertEqual(gate.status_code, 201, gate.text)
        invalid = await self.client.post(
            preset_base + "/gate",
            headers=self.caller(),
            json={"name": "Invalid", "version": 1, "minimums": {"invented": 0.9}},
        )
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(
            (
                await self.client.get(
                    preset_base + "/prompt", headers=self.caller("employee")
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.get(
                    preset_base + "/prompt", headers=self.caller("admin", "foreign")
                )
            ).status_code,
            403,
        )
        dataset = (
            await self.client.post(
                "/v1/evaluations/datasets",
                headers=self.caller(),
                json={"name": "Preset fixture", "version": 1},
            )
        ).json()
        await self.client.post(
            f"/v1/evaluations/datasets/{dataset['id']}/cases",
            headers=self.caller(),
            json={"prompt": "480 times 1", "expected_answer": "480"},
        )
        instructions = []

        async def execute(agent, window, principal):
            instructions.append(window.instruction)
            return AgentExecution(
                "preset-fixture",
                AgentResponse(
                    "480", trace=(ToolTrace("model_generation", {}, "success"),)
                ),
                "success",
            )

        payload = {
            "target_version": "preset-fixture-v1",
            "prompt_preset_id": prompt.json()["id"],
            "gate_preset_id": gate.json()["id"],
        }
        path = f"/v1/evaluations/datasets/{dataset['id']}/execute"
        with patch.object(AgentService, "run_window", execute):
            run = await self.client.post(path, headers=self.caller(), json=payload)
            self.assertEqual(run.status_code, 201, run.text)
            self.assertTrue(run.json()["passed"])
            self.assertEqual(run.json()["gate"]["name"], "Correctness v1")
            trace = await self.client.get(
                "/v1/evaluations/traces/" + run.json()["trace_ids"][0],
                headers=self.caller(),
            )
            configuration = trace.json()["steps"][0]["metadata"][
                "evaluation_configuration"
            ]
            self.assertEqual(
                configuration["prompt"]["payload"]["instruction"],
                prompt_fields["instruction"],
            )
            self.assertEqual(configuration["gate"]["id"], gate.json()["id"])
            self.assertIn("PRESET-FIXTURE", instructions[0])
            disabled = await self.client.put(
                preset_base + "/prompt/" + prompt.json()["id"],
                headers=self.caller(),
                json={"enabled": False},
            )
            self.assertEqual(disabled.status_code, 200)
            self.assertEqual(
                (
                    await self.client.post(path, headers=self.caller(), json=payload)
                ).status_code,
                403,
            )
        self.assertEqual(len(instructions), 1)
        self.assertEqual(
            (
                await self.client.get(
                    "/v1/evaluations/traces/" + run.json()["trace_ids"][0],
                    headers=self.caller(),
                )
            ).status_code,
            200,
        )

    async def test_evaluation_uses_current_account_model_without_a_global_agent(self):
        model = await self.create()
        await self.client.put(
            f"{BASE}/selection", headers=self.caller(), json={"model_id": model["id"]}
        )
        dataset = await self.client.post(
            "/v1/evaluations/datasets",
            headers=self.caller(),
            json={"name": "Current model fixture", "version": 1},
        )
        self.assertEqual(dataset.status_code, 201, dataset.text)
        case = await self.client.post(
            f"/v1/evaluations/datasets/{dataset.json()['id']}/cases",
            headers=self.caller(),
            json={"prompt": "Compute 480 times 1", "expected_answer": "480"},
        )
        self.assertEqual(case.status_code, 201, case.text)
        observed = []

        async def execute(agent, window, principal):
            observed.append((agent.model_id, principal.user_id))
            return AgentExecution("evaluation-fixture", AgentResponse("480"), "success")

        with patch.object(AgentService, "run_window", execute):
            single = await self.client.post(
                f"/v1/evaluations/cases/{case.json()['id']}/execute",
                headers=self.caller(),
                json={"target_version": "fixture-a"},
            )
            self.assertEqual(single.status_code, 201, single.text)
            self.assertEqual(single.json()["answer"], "480")
            cohort = await self.client.post(
                f"/v1/evaluations/datasets/{dataset.json()['id']}/execute",
                headers=self.caller(),
                json={"target_version": "fixture-a"},
            )
            self.assertEqual(cohort.status_code, 201, cohort.text)
            self.assertEqual(len(cohort.json()["trace_ids"]), 1)
        self.assertEqual(observed, [("fixture-a", "admin"), ("fixture-a", "admin")])

    async def test_encrypted_persistence_retained_key_revision_and_personal_policy(
        self,
    ):
        model = await self.create()
        for user, tenant in (("peer", "org"), ("admin", "foreign")):
            self.assertEqual(
                (await self.client.get(BASE, headers=self.caller(user, tenant))).json(),
                [],
            )
        stored = self.app.state.platform.database.fetch_one(
            "SELECT encrypted_key FROM workspace_models WHERE id=?", (model["id"],)
        )
        self.assertNotIn(TEST_KEY, stored["encrypted_key"])
        database = SQLiteDatabase(self.path)
        self.addCleanup(database.close)
        reopened = ModelServices(
            database,
            SECRET,
            CapabilityExecutor([]),
            None,
            lambda caller: caller.user_id == "admin",
        )
        self.assertEqual(
            reopened.agent(Principal("org", "admin"), model["id"]).model_id, "fixture-a"
        )
        edit = {**self.fields, "revision": 1, "api_key": None, "name": "Renamed"}
        updated = await self.client.put(
            f"{BASE}/{model['id']}", headers=self.caller(), json=edit
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(
            (
                await self.client.put(
                    f"{BASE}/{model['id']}", headers=self.caller(), json=edit
                )
            ).status_code,
            409,
        )
        denied = await self.client.post(
            BASE, headers=self.caller("peer"), json=self.fields
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(
            (
                await self.client.put(
                    f"{BASE}/policy",
                    headers=self.caller(),
                    json={"allow_personal_models": True},
                )
            ).status_code,
            200,
        )
        await self.create("peer")
        self.assertEqual((await self.client.get(BASE)).status_code, 401)
        secret_error = await self.client.post(
            BASE,
            headers=self.caller(),
            json={**self.fields, "api_key": "sensitive" * 600},
        )
        self.assertEqual(secret_error.status_code, 422)
        self.assertNotIn("sensitive", secret_error.text)

    async def test_approval_grants_actual_use_and_revoked_default_fails_closed(self):
        model = await self.create(scope="enterprise")
        selection = {"model_id": model["id"]}
        self.assertEqual(
            (
                await self.client.put(
                    f"{BASE}/selection", headers=self.caller("peer"), json=selection
                )
            ).status_code,
            403,
        )
        request = await self.client.post(
            f"{BASE}/{model['id']}/requests",
            headers=self.caller("peer"),
            json={"reason": "Fixture access"},
        )
        self.assertEqual(request.status_code, 201, request.text)
        request_id = request.json()["id"]
        self.assertEqual(
            (
                await self.client.post(
                    f"{BASE}/{model['id']}/requests",
                    headers=self.caller("peer"),
                    json={"reason": "Again"},
                )
            ).status_code,
            409,
        )
        decision = f"{BASE}/requests/{request_id}/decision"
        self.assertEqual(
            (
                await self.client.post(
                    decision, headers=self.caller("peer"), json={"approved": True}
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.post(
                    decision,
                    headers=self.caller(),
                    json={"approved": True, "note": "Granted"},
                )
            ).status_code,
            200,
        )
        selected = await self.client.put(
            f"{BASE}/selection", headers=self.caller("peer"), json=selection
        )
        self.assertEqual(selected.status_code, 200, selected.text)
        self.assertEqual(selected.json()["selected_id"], model["id"])
        offered = (await self.client.get(BASE, headers=self.caller("peer"))).json()[0]
        self.assertTrue(offered["can_use"])
        self.assertNotIn("base_url", offered)
        self.assertNotIn("api_key", offered)
        self.assertEqual(
            (
                await self.client.post(
                    f"{BASE}/{model['id']}/test", headers=self.caller("peer")
                )
            ).status_code,
            403,
        )
        changed = await self.client.put(
            f"{BASE}/{model['id']}",
            headers=self.caller(),
            json={**self.fields, "scope": "enterprise", "revision": 2, "api_key": None},
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        unavailable = (
            await self.client.get(f"{BASE}/selection", headers=self.caller("peer"))
        ).json()
        self.assertTrue(unavailable["unavailable_default"])
        self.assertIsNone(unavailable["selected_id"])
        with self.assertRaises(PermissionError):
            self.app.state.model_services.agent(Principal("org", "peer"), model["id"])

    async def test_provider_test_and_model_discovery_use_real_http_without_false_fallback(
        self,
    ):
        model = await self.create()
        response = await self.client.post(
            f"{BASE}/{model['id']}/test", headers=self.caller()
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["connected"])
        self.assertEqual(self.calls[-1][1], "/v1/chat/completions")
        self.assertEqual(self.calls[-1][2], "Bearer " + TEST_KEY)
        self.assertEqual(self.calls[-1][3]["model"], "fixture-a")
        discovered = await self.client.post(
            f"{BASE}/{model['id']}/discover", headers=self.caller()
        )
        self.assertEqual(discovered.json()["models"], ["fixture-a", "fixture-b"])
        for model_id in ("failing-fixture", "invalid-fixture"):
            failed = await self.create(model=model_id)
            result = await self.client.post(
                f"{BASE}/{failed['id']}/test", headers=self.caller()
            )
            self.assertEqual(result.status_code, 502, result.text)
            self.assertNotIn(TEST_KEY, result.text)
            current = next(
                item
                for item in (await self.client.get(BASE, headers=self.caller())).json()
                if item["id"] == failed["id"]
            )
            self.assertEqual(current["test_result"]["status"], "failed")

    async def test_chat_and_scheduled_execution_resolve_the_owners_selected_model(self):
        first = await self.create()
        second = await self.create(model="fixture-b")
        service = self.app.state.model_services
        owner = Principal("org", "admin")
        self.assertIs(
            service.agent(owner, first["id"]).execution_lock,
            service.agent(owner, second["id"]).execution_lock,
        )
        await self.client.put(
            f"{BASE}/selection", headers=self.caller(), json={"model_id": first["id"]}
        )
        observed = []

        async def execute(agent, window, principal):
            observed.append((agent.model_id, principal.user_id))
            return AgentExecution(
                "fixture-run",
                AgentResponse(
                    "fixture result",
                    trace=(
                        ToolTrace(
                            "model_generation",
                            {},
                            "success",
                            metadata={"model_id": agent.model_id},
                        ),
                    ),
                ),
                "success",
            )

        with patch.object(AgentService, "run_window", execute):
            chat = (
                await self.client.post(
                    "/v1/workspace/chats",
                    headers=self.caller(),
                    json={"title": "Model selection"},
                )
            ).json()
            response = await self.client.post(
                f"/v1/workspace/chats/{chat['id']}/turns",
                headers=self.caller(),
                json={"message": "Fixture", "model_connection_id": second["id"]},
            )
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.json()["status"], "succeeded")
            future = datetime.now(UTC) + timedelta(minutes=5)
            schedule_fields = {
                "name": "Account model schedule",
                "prompt": "Fixture",
                "enabled": True,
                "schedule": {
                    "frequency": "once",
                    "timezone": "UTC",
                    "date": future.date().isoformat(),
                    "time": future.time().replace(tzinfo=None).isoformat(),
                },
            }
            created = await self.client.post(
                "/v1/workspace/automations", headers=self.caller(), json=schedule_fields
            )
            self.assertEqual(created.status_code, 201, created.text)
            updated = await self.client.put(
                "/v1/workspace/automations/" + created.json()["id"],
                headers=self.caller(),
                json=schedule_fields,
            )
            self.assertEqual(updated.status_code, 200, updated.text)
            store = WorkspaceStore(self.app.state.platform.database)
            moment = datetime.now(UTC) - timedelta(seconds=5)
            definition = store.create(
                owner,
                "automation",
                {
                    "name": "Fixture schedule",
                    "prompt": "Fixture",
                    "enabled": True,
                    "schedule": {
                        "frequency": "once",
                        "timezone": "UTC",
                        "date": moment.date().isoformat(),
                        "time": moment.time().replace(tzinfo=None).isoformat(),
                    },
                },
                next_due=moment.timestamp(),
            )
            await WorkspaceService(store, None, models=service).tick()
            self.assertEqual(
                store.runs(owner, "automation", definition.id, offset=0, limit=50)[
                    0
                ].status,
                "succeeded",
            )
        self.assertEqual(observed, [("fixture-b", "admin"), ("fixture-a", "admin")])
