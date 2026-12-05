"""Exercise restart, evidence recall and review through the real Fast Agent loop."""

import json
import unittest
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import AsyncMock

import httpx

from agentic_rag.agent.service import AgentExecution, AgentService
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.contracts import AgentResponse, Evidence, Principal, RetrievalResult
from agentic_rag.long_horizon.contracts import TaskDefinition
from agentic_rag.long_horizon.service import LongHorizonService
from agentic_rag.long_horizon.store import TaskConflict, TaskStore
from agentic_rag.providers.model import ModelConnection
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

_PATH = "/v1/agent/conversations"
_FACT = "Original constraint code ZX-241."
_OUTDATED_FACT = "Original constraint code OLD-000."
_BODY = ("旧文" * 5000) + _FACT
_OWNER = Principal("tenant", "alice")


class FixtureRetriever:
    async def search(self, request, principal):
        if principal != _OWNER:
            raise AssertionError("incorrect retrieval identity")
        return RetrievalResult(request.query, (Evidence("doc-1", "Policy", _BODY),))


def _tool(name, arguments):
    return {
        "id": f"call_{name}",
        "type": "function",
        "index": 0,
        # The transport fixture follows each public tool's actual input schema.
        "function": {
            "name": name,
            "arguments": json.dumps(
                arguments if name == "rag_search" else {"request": arguments}
            ),
        },
    }


class ModelFixture(BaseHTTPRequestHandler):
    """Script tools at the model transport boundary and observe each real prompt."""

    def log_message(self, *_):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        user_message = next(
            m["content"] for m in payload["messages"] if m["role"] == "user"
        )
        state = json.loads(user_message.split("\n", 1)[1])
        tools = [
            json.loads(m["content"]) for m in payload["messages"] if m["role"] == "tool"
        ]
        self.server.observations.append((state, tools))
        if not tools:
            self.server.window_starts.append(payload["messages"])
        revision = state["revision"]
        is_invalid_attempt = revision == 2 and not self.server.failed_once
        if not tools:
            if revision == 0:
                call = _tool("rag_search", {"query": "read policy"})
            elif revision in (1, 2, 4):
                call = _tool("search_archive", {"query": "Policy"})
            else:
                reference = state["handoff"]["references"][0]
                call = _tool("read_archive", {"entry_id": reference, "offset": 9900})
        elif len(tools) == 1:
            reference = (
                tools[0]["archive_id"]
                if revision == 0
                else state["handoff"]["references"][0]
            )
            call = _tool(
                "propose_handoff",
                {
                    "summary": "Read policy evidence",
                    "next_step": "Verify source code",
                    "references": ["0" * 32] if is_invalid_attempt else [reference],
                    "ready_for_review": revision in (1, 5, 7),
                },
            )
        else:
            call = None
            if is_invalid_attempt:
                self.server.failed_once = True
        answer = {5: _OUTDATED_FACT, 7: _FACT}.get(revision, "Window work recorded.")
        self._send_completion(payload, call, answer)

    def _send_completion(self, payload, call, answer):
        delta = {"role": "assistant", "content": None if call else answer}
        if call:
            delta["tool_calls"] = [call]
        finish_reason = "tool_calls" if call else "stop"
        common = {"id": "fixture", "created": 0, "model": "fixture"}
        if payload.get("stream"):
            chunks = [
                {
                    **common,
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                },
                {
                    **common,
                    "object": "chat.completion.chunk",
                    "choices": [
                        {"index": 0, "delta": {}, "finish_reason": finish_reason}
                    ],
                },
            ]
            body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
            body += "data: [DONE]\n\n"
            content_type = "text/event-stream"
        else:
            body = json.dumps(
                {
                    **common,
                    "object": "chat.completion",
                    "choices": [
                        {"index": 0, "message": delta, "finish_reason": finish_reason}
                    ],
                }
            )
            content_type = "application/json"
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class LongHorizonTests(unittest.IsolatedAsyncioTestCase):
    async def test_bearer_routes_require_the_task_owner_and_match_archive_scope(self):
        with TemporaryDirectory() as directory:
            secret = "long-horizon-regression-test-only"
            authenticator = HmacBearerAuthenticator(secret)
            executor = CapabilityExecutor([])
            agent = AsyncMock(spec=AgentService)
            agent.model_id = "fixture"
            app = create_app(
                AppSettings(
                    database_path=":memory:",
                    long_horizon_db_path=str(Path(directory) / "tasks.db"),
                    auth_mode="bearer",
                    auth_secret=secret,
                    workspace_admins=frozenset({(_OWNER.tenant_id, "admin")}),
                ),
                business_runtime=BusinessRuntime(executor, agent),
            )

            def headers(principal):
                return {
                    "Authorization": f"Bearer {authenticator.create_token(principal)}"
                }

            definition = {"goal": "Read the policy", "criteria": ["Check the source"]}
            owner = headers(_OWNER)
            same_tenant_admin = headers(Principal(_OWNER.tenant_id, "admin"))
            same_user_other_tenant = headers(Principal("other-team", _OWNER.user_id))
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client,
            ):
                admin_session = await client.get(
                    "/v1/session", headers=same_tenant_admin
                )
                self.assertEqual(admin_session.status_code, 200, admin_session.text)
                self.assertEqual(admin_session.json()["role"], "admin")
                anonymous_create = await client.post(_PATH, json=definition)
                self.assertEqual(anonymous_create.status_code, 401)
                created = await client.post(_PATH, headers=owner, json=definition)
                self.assertEqual(created.status_code, 201, created.text)
                route = f"{_PATH}/{created.json()['id']}"
                guidance = "Use the approved policy section."
                guided = await client.post(
                    f"{route}/guidance",
                    headers=owner,
                    json={"revision": 0, "message": guidance},
                )
                self.assertEqual(guided.status_code, 200, guided.text)
                self.assertEqual(guided.json()["revision"], 1)
                query = {"query": "policy"}
                search = await client.get(
                    f"{route}/archive", headers=owner, params=query
                )
                self.assertEqual(search.status_code, 200, search.text)
                (entry,) = search.json()
                archive_route = f"{route}/archive/{entry['id']}"
                page = await client.get(archive_route, headers=owner)
                self.assertEqual(page.status_code, 200, page.text)
                self.assertEqual(page.json()["text"], guidance)

                requests = (
                    ("GET", route, {}),
                    ("POST", f"{route}/run", {"json": {"revision": 1}}),
                    (
                        "POST",
                        f"{route}/guidance",
                        {"json": {"revision": 1, "message": "Use the current policy."}},
                    ),
                    (
                        "POST",
                        f"{route}/review",
                        {"json": {"revision": 1, "verified": [True]}},
                    ),
                    ("GET", f"{route}/archive", {"params": query}),
                    ("GET", archive_route, {}),
                )
                callers = (
                    ("anonymous", {}, 401),
                    ("same-tenant admin", same_tenant_admin, 404),
                    ("same user in another tenant", same_user_other_tenant, 404),
                )
                for method, path, options in requests:
                    for label, caller, status in callers:
                        with self.subTest(method=method, path=path, caller=label):
                            result = await client.request(
                                method, path, headers=caller, **options
                            )
                            self.assertEqual(result.status_code, status, result.text)

                other_task = await client.post(_PATH, headers=owner, json=definition)
                self.assertEqual(other_task.status_code, 201, other_task.text)
                foreign_entry = await client.get(
                    f"{_PATH}/{other_task.json()['id']}/archive/{entry['id']}",
                    headers=owner,
                )
                self.assertEqual(foreign_entry.status_code, 404)
                current = await client.get(route, headers=owner)
                self.assertEqual(current.json(), guided.json())
                self.assertEqual(
                    (
                        await client.get(
                            f"{route}/archive", headers=owner, params=query
                        )
                    ).json(),
                    [entry],
                )
            agent.run_window.assert_not_awaited()

    async def test_restart_restores_task_and_exact_evidence_through_clean_agent_windows(
        self,
    ):
        server = ThreadingHTTPServer(("127.0.0.1", 0), ModelFixture)
        server.observations = []
        server.window_starts = []
        server.failed_once = False
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        with TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "task.db")
            endpoint = f"http://127.0.0.1:{server.server_port}/v1"
            async with self._api(db_path, endpoint) as client:
                created = await client.post(
                    _PATH,
                    json={
                        "goal": "Keep this exact task.  ",
                        "constraints": "Do not change scope.",
                        "criteria": ["Locate policy", "Report original code"],
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                route = f"{_PATH}/{created.json()['id']}"
                first = await client.post(
                    f"{route}/run",
                    json={"revision": 0, "max_windows": 3, "allow_review": False},
                )
                self.assertEqual(first.status_code, 409, first.text)
                record = (await client.get(route)).json()
                self.assertEqual(record["revision"], 2)
                self.assertEqual(record["status"], "active")
                self.assertTrue(record["review_deferred"])
                self.assertFalse(record["handoff"]["ready_for_review"])
                reference = record["handoff"]["references"][0]

            async with self._api(db_path, endpoint) as client:
                self.assertEqual((await client.get(route)).json(), record)
                retry = await client.post(f"{route}/run", json={"revision": 2})
                self.assertEqual(retry.status_code, 200, retry.text)
                self.assertEqual(retry.json()["revision"], 3)
                guide = await client.post(
                    f"{route}/guidance",
                    json={"revision": 3, "message": "Use the first retrieved source."},
                )
                self.assertEqual(guide.status_code, 200, guide.text)
                candidate = await client.post(
                    f"{route}/run", json={"revision": 4, "max_windows": 3}
                )
                self.assertEqual(candidate.status_code, 200, candidate.text)
                self.assertEqual(candidate.json()["status"], "awaiting_review")
                self.assertEqual(candidate.json()["revision"], 6)
                candidate_output = (
                    await client.get(f"{route}/archive/{candidate.json()['output_id']}")
                ).json()["text"]
                self.assertEqual(candidate_output, _OUTDATED_FACT)
                page = (
                    await client.get(f"{route}/archive/{reference}?offset=9900")
                ).json()
                self.assertIn(_FACT, page["text"])
                matches = (
                    await client.get(f"{route}/archive", params={"query": _FACT})
                ).json()
                self.assertIn(reference, [entry["id"] for entry in matches])
                self.assertEqual(
                    (await client.get(route, headers={"X-User-ID": "bob"})).status_code,
                    404,
                )
                rejected = await client.post(
                    f"{route}/review",
                    json={
                        "revision": 6,
                        "verified": [bool(matches), candidate_output == _FACT],
                        "notes": "Check the code again.",
                    },
                )
                self.assertEqual(rejected.json()["status"], "active")
                stale = await client.post(f"{route}/run", json={"revision": 6})
                self.assertEqual(stale.status_code, 409)
                current = await client.post(f"{route}/run", json={"revision": 7})
                self.assertEqual(current.json()["status"], "awaiting_review")
                corrected_output = (
                    await client.get(f"{route}/archive/{current.json()['output_id']}")
                ).json()["text"]
                self.assertEqual(corrected_output, _FACT)
                accepted = await client.post(
                    f"{route}/review",
                    json={
                        "revision": 8,
                        "verified": [bool(matches), corrected_output == _FACT],
                    },
                )
                self.assertEqual(accepted.json()["status"], "completed")
            starts = [state for state, tools in server.observations if not tools]
            self.assertEqual(
                [state["revision"] for state in starts], [0, 1, 2, 2, 4, 5, 7]
            )
            for state in starts:
                self.assertEqual(state["definition"], created.json()["definition"])
            for messages in server.window_starts:
                self.assertEqual(
                    [message["role"] for message in messages], ["system", "user"]
                )
                self.assertNotIn(_FACT, str(messages))
            for state in starts[4:]:
                self.assertIn("first retrieved source", state["guidance"])
            self.assertEqual(
                starts[-1]["last_review"]["notes"], "Check the code again."
            )
            observed = [
                results[0] for _, results in server.observations if len(results) == 1
            ]
            self.assertNotIn(_FACT, observed[0]["preview"])
            self.assertIn(_FACT, observed[-1]["text"])

    async def test_invalid_window_retains_revision_and_concurrent_run_is_rejected(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "task.db")
            store = TaskStore(path)
            runner = AsyncMock(
                return_value=AgentExecution(
                    "bad-window",
                    AgentResponse("Claimed complete", stop_reason="endTurn"),
                    "success",
                )
            )
            service = LongHorizonService(store, runner)
            task = service.create(
                _OWNER, TaskDefinition(goal="Continue", criteria=("Proof",))
            )
            with store.lock(task.id), self.assertRaises(TaskConflict):
                await service.advance(_OWNER, task.id, 0, 1)
            runner.assert_not_awaited()
            with self.assertRaisesRegex(TaskConflict, "without a validated handoff"):
                await service.advance(_OWNER, task.id, 0, 1)
            self.assertEqual(TaskStore(path).get(_OWNER, task.id), task)

    @asynccontextmanager
    async def _api(self, db_path, endpoint):
        executor = CapabilityExecutor([register_rag_search(FixtureRetriever())])
        runtime = BusinessRuntime(
            executor,
            AgentService(
                executor,
                ModelConnection(endpoint, "fixture", "fixture-key"),
                timeout_seconds=10,
            ),
        )
        app = create_app(
            AppSettings(database_path=":memory:", long_horizon_db_path=db_path),
            business_runtime=runtime,
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                headers={"X-Tenant-ID": _OWNER.tenant_id, "X-User-ID": _OWNER.user_id},
            ) as client,
        ):
            yield client
