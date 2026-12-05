"""Durable CI intake, strict build identity, real runner integration and no replay."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from agentic_rag.agent.service import AgentExecution
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal
from agentic_rag.evaluation.service import EvaluationService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteEvaluationStore
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.evaluation_ci import EvaluationCi, EvaluationCiConflict
from agentic_rag.runtime.evaluation_datasets import EvaluationDatasets
from agentic_rag.runtime.evaluation_presets import EvaluationPresets
from agentic_rag.runtime.evaluation_runner import EvaluationRunner
from agentic_rag.runtime.evaluation_tasks import EvaluationTasks
from agentic_rag.runtime.workspace_notices import WorkspaceNotices


class EvaluationCiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "ci.db"
        self.db = SQLiteDatabase(self.path)
        self.addCleanup(self.db.close)
        self.caller = Principal("org", "admin")
        self.ask = AsyncMock(
            return_value=AgentExecution("fixture", AgentResponse("42"), "success")
        )
        self.tasks, self.ci = self.connection(self.db)
        self.gate = self.tasks.runner.presets.create(
            self.caller,
            "gate",
            "CI fixture",
            1,
            {"minimums": {"correctness": 1, "case_coverage": 1}},
        )
        dataset = self.tasks.runner.datasets.create(
            self.caller, name="CI fixture", version=1
        )
        for index in range(2):
            self.tasks.runner.datasets.add_case(
                self.caller,
                dataset_id=dataset.id,
                prompt=f"CI fixture {index}",
                expected_answer="42",
            )
        self.payload = {
            "name": "CI task",
            "dataset_id": dataset.id,
            "execution": {
                "target_version": "ci-fixture",
                "model_connection_id": "fixture-connection",
                "prompt_preset_id": None,
                "gate_preset_id": self.gate["id"],
            },
            "schedule": None,
            "enabled": True,
            "ci_enabled": True,
        }
        self.task = self.tasks.save(self.caller, self.payload)
        self.fields = {
            "revision": self.task["revision"],
            "request_key": "ci-fixture-build-0001",
            "external_run_id": "pipeline/17",
            "source_ref": "refs/heads/dev",
        }

    def connection(self, database):
        service = EvaluationService(SQLiteEvaluationStore(database))
        runner = EvaluationRunner(
            service,
            BusinessRuntime(
                CapabilityExecutor([]),
                agent=SimpleNamespace(ask=self.ask, model_id="fixture"),
            ),
            presets=EvaluationPresets(database),
            datasets=EvaluationDatasets(database, service),
        )
        tasks = EvaluationTasks(
            database,
            runner,
            lambda principal: principal == self.caller,
            WorkspaceNotices(database),
        )
        return tasks, EvaluationCi(tasks)

    def test_rejected_task_save_leaves_dataset_draft_editable(self):
        datasets = self.tasks.runner.datasets
        draft = datasets.create(self.caller, name="Replacement dataset", version=1)
        datasets.add_case(self.caller, dataset_id=draft.id, prompt="Draft case")
        original_state = datasets.state(self.caller, draft.id)
        replacement = {**self.payload, "dataset_id": draft.id}
        expired = {
            **replacement,
            "ci_enabled": False,
            "schedule": {"frequency": "once", "date": "2000-01-01", "timezone": "UTC"},
        }
        with self.assertRaisesRegex(ValueError, "must be in the future"):
            self.tasks.save(self.caller, expired)
        with self.assertRaisesRegex(ValueError, "changed; reload"):
            self.tasks.save(self.caller, replacement, self.task["id"], 2)

        execute = self.db.execute

        def fail_task_write(sql, parameters=()):
            if sql.startswith("UPDATE evaluation_tasks SET payload="):
                raise RuntimeError("fixture write failure")
            return execute(sql, parameters)

        with (
            patch.object(self.db, "execute", side_effect=fail_task_write),
            self.assertRaisesRegex(RuntimeError, "fixture write failure"),
        ):
            self.tasks.save(self.caller, replacement, self.task["id"], 1)
        self.assertEqual(datasets.state(self.caller, draft.id), original_state)
        self.assertEqual(self.tasks.list(self.caller), [self.task])

        saved = self.tasks.save(self.caller, replacement, self.task["id"], 1)
        self.assertEqual(saved["payload"]["dataset_id"], draft.id)
        self.assertEqual(saved["revision"], 2)
        self.assertTrue(datasets.state(self.caller, draft.id)["frozen"])
        self.ask.assert_not_awaited()

    async def test_running_and_finished_retries_reuse_the_original_model_attempt(self):
        receipt, claim = self.ci.claim(self.caller, self.task["id"], self.fields)
        self.assertEqual("running", receipt["status"])
        self.assertIsNone(receipt["gate_passed"])
        duplicate, no_claim = self.ci.claim(self.caller, self.task["id"], self.fields)
        self.assertTrue(duplicate["deduplicated"])
        self.assertIsNone(no_claim)
        self.assertEqual(receipt["attempt_id"], duplicate["attempt_id"])
        self.ask.assert_not_awaited()
        with self.assertRaises(EvaluationCiConflict):
            self.ci.claim(
                self.caller,
                self.task["id"],
                {**self.fields, "external_run_id": "different-build"},
            )
        with self.assertRaises(EvaluationCiConflict):
            self.ci.claim(
                self.caller,
                self.task["id"],
                {**self.fields, "request_key": "ci-fixture-build-0002"},
            )
        await self.tasks.execute_claim(self.caller, self.task["id"], *claim)
        final = self.ci.receipt(
            self.caller, self.task["id"], self.fields["request_key"]
        )
        self.assertEqual(
            ("succeeded", True, 2),
            (final["status"], final["gate_passed"], len(final["trace_ids"])),
        )
        self.assertEqual(2, self.ask.await_count)
        self.tasks.availability(self.caller, self.task["id"], False)
        replay, no_claim = self.ci.claim(self.caller, self.task["id"], self.fields)
        self.assertEqual(final["attempt_id"], replay["attempt_id"])
        self.assertIsNone(no_claim)
        self.assertEqual(2, self.ask.await_count)
        attempt = self.tasks.attempts(self.caller, self.task["id"])[0]
        self.assertEqual(
            "pipeline/17", attempt["payload"]["trigger"]["external_run_id"]
        )
        self.assertIsNone(self.tasks.list(self.caller)[0]["payload"].get("trigger"))

    async def test_gate_failure_is_not_a_pipeline_pass_and_does_not_retry(self):
        self.ask.return_value = AgentExecution("fixture", AgentResponse("0"), "success")
        receipt, claim = self.ci.claim(self.caller, self.task["id"], self.fields)
        await self.tasks.execute_claim(self.caller, self.task["id"], *claim)
        final, no_claim = self.ci.claim(self.caller, self.task["id"], self.fields)
        self.assertEqual(
            ("gate_failed", False), (final["status"], final["gate_passed"])
        )
        self.assertEqual(receipt["attempt_id"], final["attempt_id"])
        self.assertIsNone(no_claim)
        self.assertEqual(2, self.ask.await_count)

    async def test_two_connections_claim_once_and_reopen_recovers_without_replay(self):
        another = SQLiteDatabase(self.path)
        self.addCleanup(another.close)
        _, other_ci = self.connection(another)
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(
                    service.claim, self.caller, self.task["id"], self.fields
                )
                for service in (self.ci, other_ci)
            ]
            results = [future.result(timeout=5) for future in futures]
        self.assertEqual(1, sum(claim is not None for _, claim in results))
        self.assertEqual(1, len({receipt["attempt_id"] for receipt, _ in results}))
        self.db.execute(
            "UPDATE evaluation_tasks SET active_until=? WHERE id=?",
            (time() - 1, self.task["id"]),
        )
        recovered = other_ci.receipt(
            self.caller, self.task["id"], self.fields["request_key"]
        )
        self.assertEqual(
            ("interrupted", "lease_expired", None),
            (recovered["status"], recovered["error_code"], recovered["gate_passed"]),
        )
        duplicate, claim = other_ci.claim(self.caller, self.task["id"], self.fields)
        self.assertIsNone(claim)
        self.assertEqual(recovered["attempt_id"], duplicate["attempt_id"])
        self.ask.assert_not_awaited()

    async def test_revision_pause_gate_and_actor_access_are_checked_before_new_claims(
        self,
    ):
        with self.assertRaises(EvaluationCiConflict):
            self.ci.claim(self.caller, self.task["id"], {**self.fields, "revision": 99})
        for foreign in (Principal("other", "admin"), Principal("org", "reader")):
            with self.assertRaises(PermissionError):
                self.ci.claim(foreign, self.task["id"], self.fields)
        self.tasks.runner.presets.enable(self.caller, "gate", self.gate["id"], False)
        with self.assertRaises(PermissionError):
            self.ci.claim(self.caller, self.task["id"], self.fields)
        self.assertEqual([], self.tasks.attempts(self.caller, self.task["id"]))
        self.tasks.availability(self.caller, self.task["id"], False)
        with self.assertRaises(PermissionError):
            self.ci.claim(self.caller, self.task["id"], {**self.fields, "revision": 2})
        with self.assertRaises(ValueError):
            self.tasks.save(
                self.caller,
                {
                    **self.payload,
                    "execution": {**self.payload["execution"], "gate_preset_id": None},
                },
            )

    async def test_http_acceptance_polling_deduplication_and_strict_scope(self):
        runtime = BusinessRuntime(
            CapabilityExecutor([]),
            agent=SimpleNamespace(ask=self.ask, model_id="fixture"),
        )
        app = create_app(
            AppSettings(
                database_path=str(self.path),
                auth_mode="header",
                workspace_admins=frozenset({("org", "admin")}),
            ),
            business_runtime=runtime,
        )
        self.addCleanup(app.state.platform.database.close)
        headers = {"X-Tenant-ID": "org", "X-User-ID": "admin"}
        path = f"/v1/evaluations/tasks/{self.task['id']}"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as api:
            accepted = await api.post(
                path + "/ci-trigger", headers=headers, json=self.fields
            )
            self.assertEqual(202, accepted.status_code, accepted.text)
            self.assertIsNone(accepted.json()["gate_passed"])
            receipt = await api.get(
                path + "/ci-requests/" + self.fields["request_key"], headers=headers
            )
            self.assertEqual(
                ("succeeded", True),
                (receipt.json()["status"], receipt.json()["gate_passed"]),
            )
            duplicate = await api.post(
                path + "/ci-trigger", headers=headers, json=self.fields
            )
            self.assertEqual(200, duplicate.status_code, duplicate.text)
            self.assertEqual(
                accepted.json()["attempt_id"], duplicate.json()["attempt_id"]
            )
            self.assertTrue(duplicate.json()["deduplicated"])
            self.assertEqual(2, self.ask.await_count)
            for change in (
                {"revision": True},
                {"request_key": "short"},
                {"model_connection_id": "cannot-override"},
                {"source_ref": "bad\nref"},
            ):
                rejected = await api.post(
                    path + "/ci-trigger",
                    headers=headers,
                    json={**self.fields, **change},
                )
                self.assertEqual(422, rejected.status_code, rejected.text)
            conflict = await api.post(
                path + "/ci-trigger",
                headers=headers,
                json={**self.fields, "external_run_id": "changed-build"},
            )
            self.assertEqual(409, conflict.status_code)
            forbidden = await api.post(
                path + "/ci-trigger",
                headers={**headers, "X-User-ID": "reader"},
                json=self.fields,
            )
            self.assertEqual(403, forbidden.status_code)
            self.assertEqual(2, self.ask.await_count)
