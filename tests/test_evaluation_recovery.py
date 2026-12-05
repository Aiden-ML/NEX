"""Live heartbeats, expired-attempt recovery, retained partial traces and no stale completion."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from agentic_rag.agent.service import AgentExecution
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal
from agentic_rag.evaluation.service import EvaluationService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteEvaluationStore
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.evaluation_datasets import EvaluationDatasets
from agentic_rag.runtime.evaluation_runner import EvaluationRunner
from agentic_rag.runtime.evaluation_tasks import EvaluationTasks
from agentic_rag.runtime.workspace_notices import WorkspaceNotices


class EvaluationRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "recovery.db"
        self.db = SQLiteDatabase(self.path)
        self.addCleanup(self.db.close)
        self.caller = Principal("org", "admin")
        self.evaluations = EvaluationService(SQLiteEvaluationStore(self.db))
        datasets = EvaluationDatasets(self.db, self.evaluations)
        dataset = datasets.create(self.caller, name="Recovery fixture", version=1)
        for index in range(3):
            datasets.add_case(
                self.caller,
                dataset_id=dataset.id,
                prompt=f"Fixture {index}",
                expected_answer="42",
            )
        self.ask = AsyncMock(
            return_value=AgentExecution("fixture", AgentResponse("42"), "success")
        )
        self.runner = EvaluationRunner(
            self.evaluations,
            BusinessRuntime(
                CapabilityExecutor([]),
                agent=SimpleNamespace(ask=self.ask, model_id="fixture"),
            ),
            datasets=datasets,
        )
        self.notices = WorkspaceNotices(self.db)
        self.service = EvaluationTasks(
            self.db, self.runner, lambda p: p == self.caller, self.notices
        )
        self.task = self.service.save(
            self.caller,
            {
                "name": "Recovery fixture",
                "dataset_id": dataset.id,
                "execution": {
                    "target_version": "recovery-fixture",
                    "model_connection_id": None,
                    "prompt_preset_id": None,
                    "gate_preset_id": None,
                },
                "schedule": None,
                "enabled": True,
            },
        )

    async def test_renewal_keeps_slow_live_attempt_and_cancellation_retains_interrupted_status(
        self,
    ):
        started = asyncio.Event()
        now = time()

        async def ask(*args):
            started.set()
            await asyncio.Event().wait()

        self.ask.side_effect = ask
        with (
            patch("agentic_rag.runtime.evaluation_tasks.time", side_effect=lambda: now),
            patch("agentic_rag.runtime.evaluation_tasks.HEARTBEAT_SECONDS", 0.03),
        ):
            run = asyncio.create_task(
                self.service.execute(self.caller, self.task["id"])
            )
            try:
                async with asyncio.timeout(5):
                    await started.wait()
                    query = "SELECT active_until,active_run FROM evaluation_tasks WHERE id=?"
                    params = (self.task["id"],)
                    initial = self.db.fetch_one(query, params)["active_until"]
                    # Advance the lease clock while the real heartbeat renews in a worker.
                    now = initial - 1
                    while self.db.fetch_one(query, params)["active_until"] <= initial:
                        await asyncio.sleep(0.01)
                now = initial + 1
                self.service.recover_expired("org")
                current = self.db.fetch_one(query, params)
                self.assertGreater(current["active_until"], now)
                self.assertIsNotNone(current["active_run"])
            finally:
                run.cancel()
                outcome = (await asyncio.gather(run, return_exceptions=True))[0]
            self.assertIsInstance(outcome, asyncio.CancelledError)
        attempt = self.service.attempts(self.caller, self.task["id"])[0]
        self.assertEqual("interrupted", attempt["status"])
        self.assertEqual("cancelled", attempt["error_code"])
        self.assertEqual([], attempt["trace_ids"])

    async def test_recovered_partial_attempt_cannot_start_third_call_or_overwrite_interruption(
        self,
    ):
        second = asyncio.Event()
        release = asyncio.Event()

        async def ask(*args):
            if self.ask.await_count == 2:
                second.set()
                await release.wait()
            return AgentExecution("fixture", AgentResponse("42"), "success")

        self.ask.side_effect = ask
        running = asyncio.create_task(
            self.service.execute(self.caller, self.task["id"])
        )
        await second.wait()
        attempt = self.service.attempts(self.caller, self.task["id"])[0]
        self.assertEqual(1, len(attempt["trace_ids"]))
        self.assertEqual(
            "42",
            self.evaluations.get_trace(self.caller, attempt["trace_ids"][0]).answer,
        )
        with patch(
            "agentic_rag.runtime.evaluation_tasks.time", return_value=time() + 60
        ):
            self.service.recover_expired("org")
        release.set()
        result = await running
        self.assertEqual("interrupted", result["status"])
        self.assertEqual("lease_expired", result["error_code"])
        self.assertIsNone(result["evaluation_run_id"])
        self.assertEqual(2, self.ask.await_count)
        self.assertEqual(1, len(result["trace_ids"]))
        self.service.recover_expired("org")
        self.assertEqual(1, len(self.service.attempts(self.caller, self.task["id"])))
        self.assertEqual([], self.evaluations.list_runs(self.caller))

    async def test_reopened_paused_manual_task_is_recovered_without_a_new_attempt(self):
        run_id, _ = self.service.reserve(self.caller, self.task["id"])
        self.service.availability(self.caller, self.task["id"], False)
        self.db.execute(
            "UPDATE evaluation_tasks SET active_until=1 WHERE id=?", (self.task["id"],)
        )
        reopened = SQLiteDatabase(self.path)
        self.addCleanup(reopened.close)
        resumed = EvaluationTasks(
            reopened,
            self.runner,
            lambda p: p == self.caller,
            WorkspaceNotices(reopened),
        )
        tasks = resumed.list(self.caller)
        self.assertFalse(tasks[0]["running"])
        self.assertFalse(tasks[0]["enabled"])
        attempts = resumed.attempts(self.caller, self.task["id"])
        self.assertEqual(1, len(attempts))
        self.assertEqual(run_id, attempts[0]["id"])
        self.assertEqual("interrupted", attempts[0]["status"])
        self.assertEqual(0, self.ask.await_count)
