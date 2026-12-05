"""Draft CAS, historical freezing, version lineage and larger durable evaluation cohorts."""

import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

from agentic_rag.agent.service import AgentExecution
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal
from agentic_rag.evaluation.service import EvaluationService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteEvaluationStore
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.evaluation_datasets import DatasetConflict, EvaluationDatasets
from agentic_rag.runtime.evaluation_runner import EvaluationRunner


class EvaluationDatasetVersionsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = SQLiteDatabase(Path(directory.name) / "versions.db")
        self.addCleanup(self.db.close)
        self.service = EvaluationService(SQLiteEvaluationStore(self.db))
        self.manager = EvaluationDatasets(self.db, self.service)
        self.caller = Principal("org", "admin")
        self.dataset = self.manager.create(
            self.caller, name="Version fixture", version=1
        )

    def add(self, prompt="Fixture question", answer="42"):
        return self.manager.add_case(
            self.caller,
            dataset_id=self.dataset.id,
            prompt=prompt,
            expected_answer=answer,
            metadata={"expected_status": "success", "fixture": "retained"},
        )

    async def test_draft_cas_freeze_and_fork_preserve_old_references_and_metadata(self):
        case = self.add()
        updated = self.manager.edit_case(
            self.caller,
            self.dataset.id,
            case.id,
            1,
            prompt="Edited question",
            expected_answer="43",
            expected_evidence_ids=("proof",),
        )
        self.assertEqual("43", updated.expected_answer)
        with self.assertRaises(DatasetConflict):
            self.manager.edit_case(
                self.caller,
                self.dataset.id,
                case.id,
                1,
                prompt="stale",
                expected_answer="0",
                expected_evidence_ids=(),
            )
        self.manager.freeze(self.caller, self.dataset.id)
        with self.assertRaises(DatasetConflict):
            self.add("Cannot append")
        with self.assertRaises(DatasetConflict):
            self.manager.edit_case(
                self.caller,
                self.dataset.id,
                case.id,
                3,
                prompt="Cannot change",
                expected_answer="0",
                expected_evidence_ids=(),
            )
        copied = self.manager.fork(self.caller, self.dataset.id, 2)
        self.assertEqual(self.dataset.id, copied["parent_id"])
        self.assertFalse(copied["frozen"])
        child = self.service.list_cases(self.caller, dataset_id=copied["id"])[0]
        self.assertNotEqual(case.id, child.id)
        self.assertEqual(updated.metadata, child.metadata)
        self.manager.edit_case(
            self.caller,
            copied["id"],
            child.id,
            1,
            prompt="New version",
            expected_answer="44",
            expected_evidence_ids=(),
        )
        self.assertEqual(
            "43", self.service.get_case(self.caller, case.id).expected_answer
        )
        with self.assertRaises(DatasetConflict):
            self.manager.fork(self.caller, self.dataset.id, 2)
        with self.assertRaises(PermissionError):
            self.manager.state(Principal("other", "admin"), self.dataset.id)

    async def test_six_case_background_cohort_is_frozen_complete_and_small_interactive_is_bounded(
        self,
    ):
        for index in range(6):
            self.add(f"case {index}")
        ask = AsyncMock(
            return_value=AgentExecution("fixture", AgentResponse("42"), "success")
        )
        runner = EvaluationRunner(
            self.service,
            BusinessRuntime(
                CapabilityExecutor([]),
                agent=SimpleNamespace(ask=ask, model_id="fixture"),
            ),
            datasets=self.manager,
        )
        payload = SimpleNamespace(
            model_connection_id=None,
            prompt_preset_id=None,
            gate=None,
            gate_preset_id=None,
            target_version="six-case-fixture",
        )
        with self.assertRaises(ValueError):
            await runner.dataset(self.caller, self.dataset.id, payload)
        self.assertEqual(0, ask.await_count)
        self.assertFalse(self.manager.state(self.caller, self.dataset.id)["frozen"])
        run = await runner.dataset(self.caller, self.dataset.id, payload, max_cases=50)
        self.assertEqual(6, len(run.trace_ids))
        self.assertEqual(6, ask.await_count)
        self.assertTrue(self.manager.state(self.caller, self.dataset.id)["frozen"])
        coverage = next(item for item in run.metrics if item.name == "case_coverage")
        self.assertEqual(1, coverage.value)

    async def test_existing_trace_freezes_even_without_new_control_row(self):
        case = self.add()
        from agentic_rag.evaluation.service import TraceCollector

        collector = TraceCollector(
            tenant_id="org", case_id=case.id, target_version="old", prompt=case.prompt
        )
        self.service.record_trace(self.caller, collector.finish(answer="42"))
        with self.assertRaises(DatasetConflict):
            self.add("No legacy mutation")


class EvaluationDatasetApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_edit_fork_and_frozen_boundary_use_actual_http_and_server_case_identity(
        self,
    ):
        with ExitStack() as cleanup:
            directory = cleanup.enter_context(tempfile.TemporaryDirectory())
            app = create_app(
                AppSettings(
                    database_path=str(Path(directory) / "api.db"),
                    auth_mode="header",
                    workspace_admins=frozenset({("org", "admin")}),
                ),
                business_runtime=BusinessRuntime(CapabilityExecutor([])),
            )
            cleanup.callback(app.state.platform.database.close)
            caller = {"X-Tenant-ID": "org", "X-User-ID": "admin"}
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                base = "/v1/evaluations/datasets"
                dataset = (
                    await client.post(
                        base, headers=caller, json={"name": "Version API", "version": 1}
                    )
                ).json()
                path = base + "/" + dataset["id"]
                case = (
                    await client.post(
                        path + "/cases",
                        headers=caller,
                        json={"prompt": "Initial", "expected_answer": "42"},
                    )
                ).json()
                change = {
                    "revision": 1,
                    "prompt": "Edited",
                    "expected_answer": "43",
                    "expected_evidence_ids": [],
                }
                edited = await client.put(
                    path + "/cases/" + case["id"], headers=caller, json=change
                )
                self.assertEqual(200, edited.status_code, edited.text)
                self.assertEqual(
                    409,
                    (
                        await client.put(
                            path + "/cases/" + case["id"], headers=caller, json=change
                        )
                    ).status_code,
                )
                self.assertEqual(
                    422,
                    (
                        await client.put(
                            path + "/cases/" + case["id"],
                            headers=caller,
                            json={**change, "tenant_id": "other"},
                        )
                    ).status_code,
                )
                forked = await client.post(
                    path + "/versions", headers=caller, json={"version": 2}
                )
                self.assertEqual(201, forked.status_code, forked.text)
                self.assertEqual(dataset["id"], forked.json()["parent_id"])
                manager = EvaluationDatasets(
                    app.state.platform.database, app.state.platform.evaluation_service
                )
                manager.freeze(Principal("org", "admin"), dataset["id"])
                blocked = await client.post(
                    path + "/cases", headers=caller, json={"prompt": "Must not mutate"}
                )
                self.assertEqual(409, blocked.status_code, blocked.text)
                self.assertEqual(
                    1, len((await client.get(path + "/cases", headers=caller)).json())
                )
