"""Exact cross-version cohorts, score provenance, durable snapshots and access checks."""

import os
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.evaluation.comparison import compare_runs
from agentic_rag.evaluation.contracts import TraceRun
from agentic_rag.evaluation.service import EvaluationService
from agentic_rag.persistence.evaluation_rows import trace_run
from agentic_rag.persistence.postgres import PostgresDatabase, PostgresEvaluationStore
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteEvaluationStore
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

_POSTGRES_DSN = os.getenv("NEX_DATABASE_TEST_DSN")


class EvaluationComparisonTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "comparison.db"
        self.db = SQLiteDatabase(self.path)
        self.addCleanup(self.db.close)
        self.store = SQLiteEvaluationStore(self.db)
        self.service = EvaluationService(self.store)
        self.caller = Principal("org", "admin")

    def cohort(
        self,
        version,
        references,
        answers=None,
        *,
        name="Comparison fixture",
        statuses=None,
        actual_statuses=None,
        trace_limit=None,
    ):
        dataset = self.service.create_dataset(self.caller, name=name, version=version)
        cases = [
            self.service.add_case(
                self.caller,
                dataset_id=dataset.id,
                prompt=prompt,
                expected_answer=answer,
                metadata={"expected_status": "error" if statuses else "success"},
            )
            for prompt, answer in references
        ]
        traces = []
        for index, case in enumerate(cases[:trace_limit]):
            trace = TraceRun(
                id=f"trace-{dataset.id}-{index}",
                tenant_id="org",
                owner_id="admin",
                case_id=case.id,
                target_version=f"target-{version}",
                prompt=case.prompt,
                answer=(answers or {}).get(case.prompt, case.expected_answer),
                status=(actual_statuses or {}).get(
                    case.prompt, "error" if statuses else "success"
                ),
            )
            self.service.record_trace(self.caller, trace)
            traces.append(trace.id)
        run = self.service.evaluate_dataset(
            self.caller,
            dataset_id=dataset.id,
            target_version=f"target-{version}",
            trace_ids=tuple(traces),
        )
        return dataset, cases, run

    def assert_default_cohort(self, store):
        service = EvaluationService(store)
        caller = self.caller
        dataset = service.create_dataset(caller, name="Current dataset", version=1)
        other_dataset = service.create_dataset(caller, name="Other dataset", version=1)
        current = service.add_case(caller, dataset_id=dataset.id, prompt="Current case")
        shared = service.add_case(caller, dataset_id=dataset.id, prompt="Shared case")
        excluded = service.add_case(
            caller, dataset_id=other_dataset.id, prompt="Other case"
        )
        initial = TraceRun(
            id="initial",
            tenant_id=caller.tenant_id,
            case_id=current.id,
            target_version="candidate",
            prompt=current.prompt,
            answer="Initial answer",
            owner_id=caller.user_id,
        )
        service.record_trace(caller, initial)
        current_trace = replace(
            initial, id="current", created_at=initial.created_at + timedelta(seconds=1)
        )
        service.record_trace(caller, current_trace)
        other_user = Principal(caller.tenant_id, "another-admin")
        service.record_trace(
            other_user,
            replace(current_trace, id="private", owner_id=other_user.user_id),
        )
        service.record_trace(
            caller, replace(current_trace, id="other-target", target_version="baseline")
        )
        service.record_trace(
            caller,
            replace(
                current_trace,
                id="other-case",
                case_id=excluded.id,
                prompt=excluded.prompt,
            ),
        )
        service.record_trace(
            caller,
            replace(
                current_trace,
                id="shared",
                case_id=shared.id,
                prompt=shared.prompt,
                owner_id=None,
            ),
        )

        with patch(
            "agentic_rag.persistence.sqlite.trace_run", wraps=trace_run
        ) as decode:
            run = service.evaluate_dataset(
                caller, dataset_id=dataset.id, target_version="candidate"
            )

        self.assertEqual(run.trace_ids, ("current", "shared"))
        self.assertCountEqual(
            [call.args[0]["id"] for call in decode.call_args_list],
            ["initial", "current", "shared"],
        )

    def test_default_cohort_loads_only_visible_traces_for_the_requested_target(self):
        self.assert_default_cohort(self.store)

    @unittest.skipUnless(_POSTGRES_DSN, "Requires a disposable PostgreSQL fixture")
    def test_default_cohort_filters_postgres_rows_before_decoding(self):
        schema_name = "qa_evaluation_cohort_" + uuid4().hex[:12]
        schema = sql.Identifier(schema_name)
        with psycopg.connect(_POSTGRES_DSN, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            try:
                dsn = make_conninfo(
                    _POSTGRES_DSN, options=f"-c search_path={schema_name}"
                )
                database = PostgresDatabase(dsn, connect_retries=0)
                try:
                    self.assert_default_cohort(PostgresEvaluationStore(database))
                finally:
                    database.close()
            finally:
                connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))

    async def test_new_case_ids_align_by_exact_references_and_original_scores_survive_reopen(
        self,
    ):
        _, original_cases, baseline = self.cohort(1, [("A", "42"), ("B", "8")])
        _, copied_cases, candidate = self.cohort(
            2, [("B", "8"), ("A", "42")], {"B": "0"}
        )
        self.assertTrue(
            {item.id for item in original_cases}.isdisjoint(
                item.id for item in copied_cases
            )
        )
        reopened = SQLiteDatabase(self.path)
        self.addCleanup(reopened.close)
        service = EvaluationService(SQLiteEvaluationStore(reopened))
        with patch(
            "agentic_rag.evaluation.service._score_case",
            side_effect=AssertionError("Must read saved scores"),
        ):
            result = compare_runs(service, self.caller, baseline.id, candidate.id)
        self.assertEqual(2, result["matched_cases"])
        self.assertTrue(result["cohort_comparable"])
        self.assertTrue(result["score_snapshots_complete"])
        correctness = next(
            item for item in result["metrics"] if item["name"] == "correctness"
        )
        self.assertEqual(
            (1, 0.5, -0.5, 2),
            tuple(
                correctness[key]
                for key in ("baseline", "candidate", "delta", "sample_count")
            ),
        )
        self.assertEqual(
            ["B"],
            [
                row["candidate_case"]["prompt"]
                for row in result["rows"]
                if row["regressed"]
            ],
        )
        self.assertTrue(
            all(row["alignment"] == "exact_reference" for row in result["rows"])
        )

    async def test_changed_answers_duplicates_and_missing_execution_are_never_hidden(
        self,
    ):
        _, _, baseline = self.cohort(1, [("A", "42"), ("B", "8")])
        _, _, changed = self.cohort(2, [("A", "42"), ("B", "9"), ("C", "16")])
        result = compare_runs(self.service, self.caller, baseline.id, changed.id)
        self.assertEqual((1, 3), (result["matched_cases"], result["unpaired_rows"]))
        self.assertFalse(result["cohort_comparable"])
        self.assertEqual([], result["metrics"])
        _, _, duplicate = self.cohort(3, [("A", "42"), ("A", "42")])
        result = compare_runs(self.service, self.caller, baseline.id, duplicate.id)
        self.assertEqual(0, result["matched_cases"])
        self.assertEqual(
            3, sum(row["alignment"] == "ambiguous_reference" for row in result["rows"])
        )
        _, _, incomplete = self.cohort(4, [("A", "42"), ("B", "8")], trace_limit=1)
        result = compare_runs(self.service, self.caller, baseline.id, incomplete.id)
        self.assertFalse(result["cohort_comparable"])
        self.assertTrue(
            next(
                row for row in result["rows"] if row["candidate_case"]["prompt"] == "B"
            )["status_regressed"]
        )
        _, _, expected_error = self.cohort(5, [("Guardrail", "")], statuses=True)
        _, _, same_error = self.cohort(6, [("Guardrail", "")], statuses=True)
        result = compare_runs(
            self.service, self.caller, expected_error.id, same_error.id
        )
        self.assertFalse(result["rows"][0]["regressed"])

    async def test_legacy_scores_are_labelled_and_cannot_produce_historical_deltas(
        self,
    ):
        _, _, baseline = self.cohort(1, [("A", "42")])
        _, _, candidate = self.cohort(2, [("A", "42")])
        legacy = replace(baseline, id="legacy-run")
        self.store.save_run(legacy)
        result = compare_runs(self.service, self.caller, legacy.id, candidate.id)
        self.assertTrue(result["cohort_comparable"])
        self.assertFalse(result["score_snapshots_complete"])
        self.assertEqual(
            "current_scorer_reconstruction", result["baseline"]["score_source"]
        )
        self.assertEqual([], result["metrics"])
        self.assertEqual([], result["rows"][0]["changes"])
        for caller, error in (
            (Principal("org", "reader"), PermissionError),
            (Principal("foreign", "admin"), PermissionError),
        ):
            with self.assertRaises(error):
                compare_runs(self.service, caller, baseline.id, candidate.id)
        with self.assertRaises(ValueError):
            compare_runs(self.service, self.caller, baseline.id, baseline.id)
        _, _, unrelated = self.cohort(3, [("A", "42")], name="Unrelated")
        with self.assertRaises(ValueError):
            compare_runs(self.service, self.caller, baseline.id, unrelated.id)

    async def test_parameter_and_contributing_case_changes_exclude_aggregate_deltas(
        self,
    ):
        from agentic_rag.evaluation.service import _score_case

        _, _, baseline = self.cohort(1, [("A", "42")])

        def different_k(case, trace):
            return tuple(
                replace(metric, metadata={**metric.metadata, "k": 7})
                if "k" in metric.metadata
                else metric
                for metric in _score_case(case, trace)
            )

        with patch(
            "agentic_rag.evaluation.service._score_case", side_effect=different_k
        ):
            _, _, candidate = self.cohort(2, [("A", "42")])
        result = compare_runs(self.service, self.caller, baseline.id, candidate.id)
        self.assertNotIn("recall_at_k", {item["name"] for item in result["metrics"]})
        self.assertEqual(
            {5, 7},
            {
                item["k"]
                for item in result["excluded_metrics"]
                if item["name"] == "recall_at_k"
            },
        )
        self.assertIn("correctness", {item["name"] for item in result["metrics"]})
        _, _, complete = self.cohort(3, [("A", "42"), ("B", "8")])
        _, _, failed = self.cohort(
            4, [("A", "42"), ("B", "8")], actual_statuses={"B": "error"}
        )
        result = compare_runs(self.service, self.caller, complete.id, failed.id)
        self.assertTrue(result["cohort_comparable"])
        self.assertNotIn("correctness", {item["name"] for item in result["metrics"]})
        self.assertIn(
            "correctness", {item["name"] for item in result["excluded_metrics"]}
        )
        self.assertTrue(
            next(
                row for row in result["rows"] if row["candidate_case"]["prompt"] == "B"
            )["status_regressed"]
        )

    async def test_snapshot_write_failure_rolls_back_summary_and_changed_summary_fails_closed(
        self,
    ):
        _, _, baseline = self.cohort(1, [("A", "42")])
        with self.assertRaises(ValueError):
            self.store.save_scored_run(
                baseline, self.service.result_snapshot(self.caller, baseline.id)
            )
        original_execute = self.db.execute

        def fail_snapshot(sql, parameters=()):
            if sql.startswith("INSERT INTO evaluation_result_snapshots"):
                raise RuntimeError("Simulated snapshot disk failure")
            return original_execute(sql, parameters)

        before = len(self.service.list_runs(self.caller))
        with (
            patch.object(self.db, "execute", side_effect=fail_snapshot),
            self.assertRaises(RuntimeError),
        ):
            self.cohort(2, [("B", "8")])
        self.assertEqual(before, len(self.service.list_runs(self.caller)))
        self.store.save_run(replace(baseline, target_version="tampered"))
        with self.assertRaises(ValueError):
            self.service.list_results(self.caller, baseline.id, offset=0, limit=10)

    async def test_http_comparison_requires_current_admin_and_distinct_runs(self):
        app = create_app(
            AppSettings(
                database_path=str(self.path),
                auth_mode="header",
                workspace_admins=frozenset({("org", "admin")}),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        self.addCleanup(app.state.platform.database.close)
        _, _, baseline = self.cohort(1, [("A", "42")])
        _, _, candidate = self.cohort(2, [("A", "42")])
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as api:
            params = {"baseline_run_id": baseline.id, "candidate_run_id": candidate.id}
            headers = {"X-Tenant-ID": "org", "X-User-ID": "admin"}
            response = await api.get(
                "/v1/evaluations/comparisons", headers=headers, params=params
            )
            self.assertEqual(200, response.status_code, response.text)
            self.assertEqual(1, response.json()["matched_cases"])
            denied = await api.get(
                "/v1/evaluations/comparisons",
                headers={**headers, "X-User-ID": "reader"},
                params=params,
            )
            self.assertEqual(403, denied.status_code)
            duplicate = await api.get(
                "/v1/evaluations/comparisons",
                headers=headers,
                params={**params, "candidate_run_id": baseline.id},
            )
            self.assertEqual(400, duplicate.status_code)
