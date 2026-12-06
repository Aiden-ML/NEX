"""Exercise the real sibling Taskboard HTTP/SQLite service in an isolated directory.

Model output is substituted here; browser acceptance separately uses a real model.
The suite never reads or mutates the user's existing Taskboard database.
"""

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from agentic_rag.agent.service import AgentExecution
from agentic_rag.api.app import create_app
from agentic_rag.api.taskboard import create_taskboard_router
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.taskboard import TaskboardGateway
from agentic_rag.runtime.taskboard_jobs import (
    TaskboardExtractionConflict,
    TaskboardJobs,
)


class FixtureAgent:
    """Deterministic model substitute; never evidence of a real LLM call."""

    async def run_window(self, window, principal):
        if "Extract actionable" in window.instruction:
            answer = json.dumps(
                {
                    "tasks": [
                        {
                            "title": "First calculation",
                            "description": "Compute 480 times 8",
                        },
                        {
                            "title": "Second calculation",
                            "description": "Compute 480 times 9",
                        },
                    ]
                }
            )
        elif "readiness check" in window.instruction:
            answer = json.dumps(
                {
                    "action": "wait" if "WAIT-FIXTURE" in window.message else "run",
                    "reason": "fixture decision",
                }
            )
        else:
            answer = "3840 fixture result"
        return AgentExecution("fixture", AgentResponse(answer), "success")


class FixtureWorkspace:
    def require_agent(self, principal):
        return FixtureAgent()


class TaskboardPolicyTests(unittest.IsolatedAsyncioTestCase):
    """Exercise NEX policy state with SQLite and a deterministic upstream contract."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = SQLiteDatabase(Path(directory.name) / "nex.db")
        self.addCleanup(self.db.close)
        self.owner = Principal("org", "member")
        self.admin = Principal("org", "admin")
        self.gateway = TaskboardGateway(self.db, lambda caller: caller == self.admin)
        self.jobs = TaskboardJobs(self.gateway, None, FixtureWorkspace())
        self.db.execute(
            "INSERT INTO nex_taskboard_projects VALUES (?,?,?)",
            ("project", self.owner.tenant_id, self.owner.user_id),
        )
        self.jobs.save_policy(self.owner, "project", True, 1, True)

    async def test_extraction_retains_partial_receipt_and_rejects_repeated_writes(self):
        task = {
            "id": "parent",
            "projectId": "project",
            "title": "Extract actions",
            "description": "Synthetic fixture",
        }
        child = {
            "id": "child",
            "identifier": "TEST-1",
            "title": "First calculation",
            "version": 1,
        }
        with (
            patch.object(self.gateway, "task", return_value=task),
            patch.object(
                self.gateway,
                "json",
                side_effect=[{"task": child}, ValueError("Could not link child")],
            ) as board,
        ):
            receipt = await self.jobs.extract(self.owner, task["id"])
            self.assertEqual("partial", receipt["status"])
            self.assertEqual(
                ["child"], [item["id"] for item in receipt["result"]["children"]]
            )
            self.assertEqual(2, board.await_count)
            app = FastAPI()
            app.include_router(
                create_taskboard_router(self.gateway, lambda: self.owner, self.jobs)
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://fixture"
            ) as client:
                repeated = await client.post(
                    "/v1/workspace/taskboard/issues/parent/extract", json={}
                )
            self.assertEqual(409, repeated.status_code)
            self.assertIn("existing child issues", repeated.json()["detail"])
            self.assertEqual(2, board.await_count)
        self.assertEqual([receipt], self.jobs.runs(self.owner, "project"))

    async def test_extraction_can_retry_after_failure_before_board_write(self):
        task = {
            "id": "parent",
            "projectId": "project",
            "title": "Extract actions",
            "description": "Synthetic fixture",
        }
        with (
            patch.object(self.gateway, "task", return_value=task),
            patch.object(self.gateway, "json") as board,
            patch.object(
                FixtureAgent,
                "run_window",
                return_value=AgentExecution(
                    "fixture", AgentResponse("invalid"), "success"
                ),
            ) as model,
        ):
            first = await self.jobs.extract(self.owner, task["id"])
            retry = await self.jobs.extract(self.owner, task["id"])
            self.assertEqual("failed", first["status"])
            self.assertEqual("failed", retry["status"])
            self.assertNotEqual(first["id"], retry["id"])
            self.assertEqual(2, model.await_count)
            board.assert_not_awaited()

    async def test_extraction_records_invalid_board_response_without_replay(self):
        task = {
            "id": "parent",
            "projectId": "project",
            "title": "Extract actions",
            "description": "Synthetic fixture",
        }
        with (
            patch.object(self.gateway, "task", return_value=task),
            patch.object(self.gateway, "json", return_value={"task": None}) as board,
        ):
            receipt = await self.jobs.extract(self.owner, task["id"])
            self.assertEqual("failed", receipt["status"])
            self.assertEqual([], receipt["result"]["children"])
            self.assertIn("child issue receipt", receipt["error_code"])
            self.assertEqual([receipt], self.jobs.runs(self.owner, "project"))
            with self.assertRaises(TaskboardExtractionConflict):
                await self.jobs.extract(self.owner, task["id"])
            board.assert_awaited_once()

    async def test_static_head_checks_the_same_asset_scope_as_get(self):
        with patch.object(
            self.gateway,
            "request",
            new_callable=AsyncMock,
            return_value=(200, {"content-type": "text/html"}, b""),
        ) as upstream:
            status, headers, content = await self.gateway.bridge(self.owner, "HEAD", "")
        upstream.assert_awaited_once_with(self.owner, "HEAD", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "text/html")
        self.assertEqual(content, b"")

    async def test_scan_uses_the_current_owner_and_recurrence_after_claiming(self):
        fetch_all = self.db.fetch_all
        start = time.time() + 10

        def transfer_after_read(sql, parameters=()):
            rows = fetch_all(sql, parameters)
            if "WHERE enabled=1 AND next_due<=" in sql:
                with patch(
                    "agentic_rag.runtime.taskboard_jobs.time", return_value=start - 6
                ):
                    self.jobs.save_policy(self.admin, "project", True, 7, False)
            return rows

        with (
            patch("agentic_rag.runtime.taskboard_jobs.time", return_value=start),
            patch.object(self.db, "fetch_all", side_effect=transfer_after_read),
            patch.object(
                self.gateway, "json", new=AsyncMock(return_value={"tasks": []})
            ) as upstream,
        ):
            await self.jobs.tick()

        upstream.assert_awaited_once_with(
            self.admin, "GET", "/api/tasks?projectId=project"
        )
        policy = self.jobs.policy(self.admin, "project")
        self.assertTrue(policy["enabled"])
        self.assertEqual(start + 7 * 60, policy["next_due"])
        with self.assertRaises(PermissionError):
            self.jobs.save_policy(self.owner, "project", False, 1, True)

    async def test_pause_during_readiness_does_not_start_issue_execution(self):
        start = time.time() + 10
        fixture = {
            "id": "issue",
            "status": "todo",
            "title": "Fixture",
            "description": "Read sample",
        }

        async def pause_during_readiness(window, principal):
            self.jobs.save_policy(self.admin, "project", False, 4, False)
            return await FixtureAgent().run_window(window, principal)

        model = FixtureAgent()
        with (
            patch("agentic_rag.runtime.taskboard_jobs.time", return_value=start),
            patch.object(
                self.gateway,
                "json",
                new=AsyncMock(side_effect=[{"tasks": [fixture]}, {"comments": []}]),
            ),
            patch.object(self.jobs.workspace, "require_agent", return_value=model),
            patch.object(model, "run_window", side_effect=pause_during_readiness),
            patch.object(self.jobs, "execute", new_callable=AsyncMock) as execute,
        ):
            await self.jobs.tick()

        execute.assert_not_awaited()
        policy = self.jobs.policy(self.admin, "project")
        self.assertFalse(policy["enabled"])
        self.assertEqual(self.admin.user_id, policy["owner_id"])
        self.assertEqual(4, policy["interval_minutes"])

    async def test_replaced_scan_cannot_reserve_an_issue_after_task_lookup(self):
        lease_due = self.jobs.policy(self.owner, "project")["next_due"]

        async def task_after_pause(principal, identifier):
            self.jobs.save_policy(self.admin, "project", False, 5, False)
            return {"id": identifier, "projectId": "project", "status": "todo"}

        with (
            patch.object(self.gateway, "task", side_effect=task_after_pause),
            patch.object(self.gateway, "json", new_callable=AsyncMock) as upstream,
        ):
            result = await self.jobs.execute(
                self.owner, "issue", scan_lease=("project", lease_due)
            )

        self.assertIsNone(result)
        self.assertEqual([], self.jobs.runs(self.owner, "project"))
        upstream.assert_not_awaited()


class TaskboardIntegrationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(
            os.getenv(
                "NEX_TASKBOARD_TEST_ROOT",
                str(Path(__file__).resolve().parents[3] / "dashi-taskboard"),
            )
        )
        node = shutil.which("node")
        if not node or not (root / "server/index.mjs").exists():
            raise unittest.SkipTest(
                "Real sibling Taskboard checkout and Node are required"
            )
        cls.directory = tempfile.TemporaryDirectory()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        cls.origin = f"http://127.0.0.1:{port}"
        environment = {
            **os.environ,
            "CODEX_TASKBOARD_HOST": "127.0.0.1",
            "CODEX_TASKBOARD_PORT": str(port),
            "CODEX_TASKBOARD_DATA_DIR": cls.directory.name,
        }
        cls.process = subprocess.Popen(
            [node, str(root / "server/index.mjs")],
            cwd=root,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(80):
                if cls.process.poll() is not None:
                    raise RuntimeError("Isolated Taskboard process exited")
                try:
                    if (
                        httpx.get(cls.origin + "/health", timeout=0.5).status_code
                        == 200
                    ):
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            raise RuntimeError("Isolated Taskboard did not become healthy")
        except BaseException:
            cls.process.terminate()
            cls.process.wait(5)
            cls.directory.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        cls.process.wait(10)
        cls.directory.cleanup()

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = SQLiteDatabase(str(Path(directory.name) / "nex.db"))
        self.addCleanup(self.database.close)
        self.principal = Principal("org-a", "member-a")
        self.other = Principal("org-b", "member-b")
        self.gateway = TaskboardGateway(
            self.database,
            lambda caller: caller.user_id == "admin",
            lambda caller: "Authenticated " + caller.user_id,
            origin=self.origin,
        )
        self.jobs = TaskboardJobs(self.gateway, None, FixtureWorkspace())
        status, _, body = await self.gateway.bridge(
            self.principal,
            "POST",
            "api/projects",
            body=json.dumps({"name": "Isolated NEX project"}).encode(),
            headers={"content-type": "application/json"},
        )
        self.assertEqual(status, 201, body)
        self.project = json.loads(body)["project"]["id"]

    async def create_task(self, title="fixture issue", status="todo"):
        response, _, body = await self.gateway.bridge(
            self.principal,
            "POST",
            "api/tasks",
            body=json.dumps(
                {
                    "projectId": self.project,
                    "title": title,
                    "description": "Synthetic fixture only",
                    "status": status,
                }
            ).encode(),
            headers={
                "content-type": "application/json",
                "x-taskboard-user-id": "forged",
                "x-taskboard-user-name": "forged",
            },
        )
        self.assertEqual(response, 201, body)
        return json.loads(body)["task"]

    async def test_adapter_requires_authentication_and_server_derived_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"AGENTIC_RAG_TASKBOARD_URL": self.origin}):
                app = create_app(
                    AppSettings(
                        database_path=str(Path(directory) / "api.db"),
                        auth_mode="header",
                    ),
                    business_runtime=BusinessRuntime(CapabilityExecutor([])),
                )
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client:
                    path = "/v1/workspace/taskboard/bridge/api/projects"
                    self.assertEqual((await client.get(path)).status_code, 401)
                    headers = {"X-Tenant-ID": "api-org-a", "X-User-ID": "alice"}
                    created = await client.post(
                        path, headers=headers, json={"name": "Authenticated fixture"}
                    )
                    self.assertEqual(created.status_code, 201, created.text)
                    project = created.json()["project"]["id"]
                    outsider = {"X-Tenant-ID": "api-org-b", "X-User-ID": "alice"}
                    self.assertEqual(
                        (await client.get(path, headers=outsider)).json(),
                        {"projects": []},
                    )
                    denied = await client.get(
                        "/v1/workspace/taskboard/bridge/api/tasks?projectId=" + project,
                        headers=outsider,
                    )
                    self.assertEqual(denied.status_code, 403, denied.text)
                    denied = await client.post(
                        "/v1/workspace/taskboard/projects/import",
                        headers=headers,
                        json={"project_id": project},
                    )
                    self.assertEqual(denied.status_code, 403, denied.text)
            finally:
                app.state.platform.database.close()

    async def test_gateway_isolates_projects_actors_comments_and_preferences(self):
        task = await self.create_task()
        self.assertEqual(task["creatorId"], self.principal.user_id)
        self.assertEqual(task["creatorName"], "Authenticated member-a")
        status, _, body = await self.gateway.bridge(self.other, "GET", "api/projects")
        self.assertEqual(json.loads(body)["projects"], [])
        with self.assertRaises(PermissionError):
            await self.gateway.task(self.other, task["id"])
        with self.assertRaises(PermissionError):
            await self.gateway.bridge(
                self.other, "GET", "api/tasks", query="projectId=" + self.project
            )
        with self.assertRaises(KeyError):
            await self.gateway.bridge(self.principal, "GET", "api/local/cloud-session")
        with self.assertRaises(ValueError):
            await self.gateway.bridge(self.principal, "GET", "api/tasks/..")
        path = f"api/tasks/{task['id']}/comments"
        status, _, body = await self.gateway.bridge(
            self.principal,
            "POST",
            path,
            body=b'{"body":"Actual scoped comment"}',
            headers={"content-type": "application/json"},
        )
        self.assertEqual(status, 201, body)
        comment = json.loads(body)["comment"]
        with self.assertRaises(KeyError):
            await self.gateway.bridge(
                self.other,
                "PATCH",
                "api/comments/" + comment["id"],
                body=json.dumps({"version": comment["version"], "body": "no"}).encode(),
                headers={"content-type": "application/json"},
            )
        await self.gateway.bridge(
            self.principal,
            "PATCH",
            "api/client-storage",
            body=b'{"key":"fixture","value":"private preference"}',
            headers={"content-type": "application/json"},
        )
        _, _, body = await self.gateway.bridge(self.other, "GET", "api/client-storage")
        self.assertEqual(json.loads(body), {"entries": {}})
        with self.assertRaises(PermissionError):
            await self.gateway.import_project(Principal("org-b", "admin"), self.project)

    async def test_extraction_links_children_is_idempotent_and_execution_persists_output(
        self,
    ):
        parent = await self.create_task()
        first = await self.jobs.extract(self.principal, parent["id"])
        self.assertEqual(first["status"], "succeeded", first)
        self.assertEqual(len(first["result"]["children"]), 2)
        repeated = await self.jobs.extract(self.principal, parent["id"])
        self.assertEqual(repeated["id"], first["id"])
        child = first["result"]["children"][0]
        result = await self.jobs.execute(self.principal, child["id"])
        self.assertEqual(result["status"], "succeeded", result)
        current = await self.gateway.task(self.principal, child["id"])
        self.assertEqual(current["status"], "in_review")
        comments = await self.gateway.json(
            self.principal, "GET", f"/api/tasks/{child['id']}/comments"
        )
        self.assertIn("3840", comments["comments"][0]["body"])
        self.assertEqual(
            len(
                (
                    await self.gateway.json(
                        self.principal, "GET", f"/api/tasks?projectId={self.project}"
                    )
                )["tasks"]
            ),
            3,
        )

    async def test_automatic_scan_skips_waiting_and_leaves_review_for_confirmation(
        self,
    ):
        actionable = await self.create_task("actionable fixture")
        waiting = await self.create_task("WAIT-FIXTURE approval pending")
        self.jobs.save_policy(self.principal, self.project, True, 1, True)
        with patch(
            "agentic_rag.runtime.taskboard_jobs.time", return_value=time.time() + 10
        ):
            await self.jobs.tick()
        self.assertEqual(
            (await self.gateway.task(self.principal, waiting["id"]))["status"], "todo"
        )
        self.assertEqual(
            (await self.gateway.task(self.principal, actionable["id"]))["status"],
            "in_review",
        )
        self.assertFalse(self.jobs.policy(self.principal, self.project)["enabled"])
        self.assertIn(
            "succeeded", self.jobs.policy(self.principal, self.project)["last_message"]
        )
