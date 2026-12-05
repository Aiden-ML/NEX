import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from agentic_rag.agent.service import AgentExecution
from agentic_rag.api.__main__ import main as api_main
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse, Principal, ToolTrace
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.evaluation.service import EvaluationService, TraceCollector
from agentic_rag.persistence.sqlite import (
    SQLiteDatabase,
    SQLiteDataPlatformStore,
    SQLiteEvaluationStore,
)
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class ProductionBackendTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_evaluation_reads_exact_cohort_and_isolates_private_traces(self):
        runtime = BusinessRuntime(CapabilityExecutor([]), agent=AsyncMock())
        runtime.agent.ask.return_value = AgentExecution(
            "agent-run",
            AgentResponse(
                "Invoice [证据:policy]",
                trace=(
                    ToolTrace(
                        "rag_search", {"query": "Expense?"}, "success", ("policy",)
                    ),
                    ToolTrace(
                        "model_generation",
                        {},
                        "success",
                        latency_ms=42.0,
                        metadata={"cited_evidence_ids": ("policy",)},
                    ),
                ),
            ),
            "success",
        )
        app = create_app(
            AppSettings(
                database_path=":memory:",
                auth_mode="header",
                workspace_admins=frozenset(
                    {("tenant", "alice"), ("tenant", "bob"), ("other", "alice")}
                ),
            ),
            business_runtime=runtime,
        )
        headers = {"X-Tenant-ID": "tenant", "X-User-ID": "alice"}
        evaluation = "/v1/evaluations"
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                headers=headers,
            ) as client,
        ):
            dataset = (
                await client.post(
                    f"{evaluation}/datasets", json={"name": "Policy", "version": 1}
                )
            ).json()
            dataset_id = dataset["id"]
            cases_path = f"{evaluation}/datasets/{dataset_id}/cases"
            case = (
                await client.post(
                    cases_path,
                    json={"prompt": "Expense?", "expected_evidence_ids": ["policy"]},
                )
            ).json()
            second = (
                await client.post(cases_path, json={"prompt": "Another question?"})
            ).json()
            target = {"target_version": "v1"}
            executed = await client.post(
                f"{evaluation}/cases/{case['id']}/execute", json=target
            )
            self.assertEqual(executed.status_code, 201, executed.text)
            trace_id = executed.json()["id"]
            runtime.agent.ask.assert_awaited_once_with(
                "Expense?", Principal("tenant", "alice")
            )

            failure = CapabilityError("timeout", "Agent execution timed out")
            failure.trace = ToolTrace(
                "model_generation", {}, "timeout", error=str(failure), latency_ms=100.0
            )
            runtime.agent.ask.side_effect = failure
            failed = await client.post(
                f"{evaluation}/cases/{second['id']}/execute", json=target
            )
            self.assertEqual(failed.status_code, 201, failed.text)
            self.assertEqual(failed.json()["status"], "timeout")
            failed_id = failed.json()["id"]

            gate = {"name": "release", "minimums": {"recall_at_k": 1.0}}
            for trace_ids, expected_coverage in [
                ([trace_id], 0.5),
                ([trace_id, failed_id], 1.0),
            ]:
                created = await client.post(
                    f"{evaluation}/runs",
                    json={
                        **target,
                        "dataset_id": dataset_id,
                        "trace_ids": trace_ids,
                        "gate": gate,
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                result = created.json()
                self.assertFalse(result["passed"])
                self.assertEqual(result["metrics"][0]["value"], expected_coverage)
                self.assertEqual(result["trace_ids"], trace_ids)
            run_path = f"{evaluation}/runs/{result['id']}"
            self.assertEqual((await client.get(run_path)).json(), result)
            page = (await client.get(f"{run_path}/results?limit=1&offset=1")).json()
            self.assertEqual(page[0]["trace_id"], failed_id)
            self.assertEqual(
                [metric["name"] for metric in page[0]["metrics"]], ["latency_ms"]
            )
            detail = (await client.get(f"{evaluation}/traces/{trace_id}")).json()
            self.assertEqual(
                [step["kind"] for step in detail["steps"]], ["retrieval", "generation"]
            )
            self.assertEqual(detail["steps"][1]["cited_evidence_ids"], ["policy"])
            review_path = f"{evaluation}/traces/{trace_id}/reviews"
            self.assertEqual((await client.get(review_path)).json(), [])

            def normalize_review(review):
                return {
                    **review,
                    "created_at": datetime.fromisoformat(review["created_at"]),
                }

            saved_reviews = []
            for label in ("correct", "needs follow-up"):
                saved = await client.post(
                    review_path, json={"label": label, "comment": "Review note"}
                )
                self.assertEqual(saved.status_code, 201, saved.text)
                self.assertEqual(saved.json()["reviewer_id"], "alice")
                saved_reviews.insert(0, normalize_review(saved.json()))
            self.assertEqual(
                [
                    normalize_review(item)
                    for item in (await client.get(review_path)).json()
                ],
                saved_reviews,
            )
            self.assertEqual(
                (await client.get(f"{evaluation}/traces/{failed_id}/reviews")).json(),
                [],
            )
            self.assertEqual(
                (
                    await client.get(review_path, headers={"X-Tenant-ID": "other"})
                ).status_code,
                403,
            )
            peer = {"X-User-ID": "bob"}
            for path in (
                run_path,
                f"{run_path}/results",
                f"{evaluation}/traces/{trace_id}",
                review_path,
            ):
                self.assertEqual(
                    (await client.get(path, headers=peer)).status_code, 403
                )
            self.assertEqual(
                (await client.get(f"{evaluation}/runs", headers=peer)).json(), []
            )

    def test_api_entrypoint_honors_host_and_port(self):
        with patch("agentic_rag.api.__main__.uvicorn.run") as run:
            api_main(["--host", "127.0.0.1", "--port", "8765"])
        run.assert_called_once_with(
            "agentic_rag.api.app:create_app",
            factory=True,
            host="127.0.0.1",
            port=8765,
        )

    def test_api_entrypoint_defaults_to_loopback_and_allows_explicit_binds(self):
        for environment, arguments, host, port in (
            ({}, [], "127.0.0.1", 8000),
            (
                {"AGENTIC_RAG_HOST": "0.0.0.0", "AGENTIC_RAG_PORT": "8765"},
                [],
                "0.0.0.0",
                8765,
            ),
            ({"AGENTIC_RAG_HOST": "127.0.0.1"}, ["--host", "::1"], "::1", 8000),
        ):
            with (
                self.subTest(environment=environment, arguments=arguments),
                patch.dict(os.environ, environment, clear=True),
                patch("agentic_rag.api.__main__.uvicorn.run") as run,
            ):
                api_main(arguments)
                run.assert_called_once_with(
                    "agentic_rag.api.app:create_app", factory=True, host=host, port=port
                )

    def test_production_settings_and_bearer_authentication(self):
        settings = AppSettings(
            environment="production",
            database_path=":memory:",
            database_url="postgresql://app:secret@db/app",
            auth_mode="bearer",
            auth_secret="s" * 32,
            cors_origins=("https://app.example.com",),
            docs_enabled=False,
        )
        settings.validate()
        authenticator = HmacBearerAuthenticator(settings.auth_secret)
        token = authenticator.create_token(Principal("tenant-a", "user-a"))
        principal = authenticator.authenticate(f"Bearer {token}")
        self.assertEqual(
            (principal.tenant_id, principal.user_id), ("tenant-a", "user-a")
        )

        with self.assertRaises(ValueError):
            AppSettings(
                environment="production",
                database_path=":memory:",
                database_url="postgresql://app:secret@db/app",
                auth_mode="header",
                cors_origins=("https://app.example.com",),
            ).validate()

        with self.assertRaises(ValueError):
            AppSettings(
                environment="production",
                database_path=":memory:",
                auth_mode="bearer",
                auth_secret="s" * 32,
                cors_origins=("https://app.example.com",),
            ).validate()

        with self.assertRaisesRegex(ValueError, "AGENTIC_RAG_DOCS_ENABLED=false"):
            AppSettings(
                environment="production",
                database_path=":memory:",
                database_url="postgresql://app:secret@db/app",
                auth_mode="bearer",
                auth_secret="s" * 32,
                cors_origins=("https://app.example.com",),
                docs_enabled=True,
            ).validate()

    async def test_sqlite_persists_data_and_evaluation_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "platform.db")
            principal = Principal("tenant-a", "user-a")
            database = SQLiteDatabase(path)
            data_store = SQLiteDataPlatformStore(database)
            evaluation_store = SQLiteEvaluationStore(database)
            data_service = DataPlatformService(data_store, InMemoryIndexPublisher())
            evaluation_service = EvaluationService(evaluation_store)

            source = data_service.register_source(
                principal, name="制度", kind=SourceKind.FILE
            )
            version, job_id = data_service.ingest_text(
                principal,
                source_id=source.id,
                document_key="policy",
                name="policy.txt",
                text="差旅报销需要发票。",
            )
            data_service.process_document(principal, version.id, job_id)
            dataset = evaluation_service.create_dataset(
                principal, name="回归集", version=1
            )
            case = evaluation_service.add_case(
                principal, dataset_id=dataset.id, prompt="差旅报销需要什么？"
            )
            trace = TraceCollector(
                tenant_id=principal.tenant_id,
                case_id=case.id,
                target_version="agent-v1",
                prompt=case.prompt,
            ).finish(answer="需要发票。")
            evaluation_service.record_trace(principal, trace)
            review = evaluation_service.submit_human_review(
                principal,
                trace_id=trace.id,
                reviewer_id=principal.user_id,
                label="通过",
                comment="证据一致",
            )
            database.close()

            reopened = SQLiteDatabase(path)
            self.assertEqual(
                SQLiteDataPlatformStore(reopened)
                .get_version("tenant-a", version.id)
                .status.value,
                "published",
            )
            self.assertEqual(
                SQLiteEvaluationStore(reopened).get_trace("tenant-a", trace.id).answer,
                "需要发票。",
            )
            self.assertEqual(
                EvaluationService(SQLiteEvaluationStore(reopened)).list_human_reviews(
                    principal, trace.id
                ),
                [review],
            )
            reopened.close()

    async def test_api_health_auth_and_middle_platform_flow(self):
        app = create_app(AppSettings(database_path=":memory:", auth_mode="header"))
        transport = httpx.ASGITransport(app=app)
        headers = {"X-Tenant-ID": "tenant-a", "X-User-ID": "user-a"}
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            self.assertEqual(
                (await client.get("/health/live")).json(),
                {"status": "ok", "service": "agentic-rag"},
            )
            schema_response = await client.get("/openapi.json")
            schema = schema_response.json()
            self.assertEqual(schema["info"]["title"], "NEX API")
            text_intake = schema["paths"]["/v1/data/documents/text"]["post"]
            body = text_intake["requestBody"]
            self.assertTrue(body["required"])
            self.assertCountEqual(
                body["content"]["application/json"]["schema"]["required"],
                ["source_id", "document_key", "name", "text"],
            )
            self.assertIn("413", text_intake["responses"])
            self.assertEqual((await client.get("/metrics")).status_code, 401)
            metrics_response = await client.get("/metrics", headers=headers)
            self.assertEqual(metrics_response.status_code, 200)
            self.assertIn("agentic_rag_http_requests_total", metrics_response.text)
            self.assertEqual(
                (
                    await client.post(
                        "/v1/evaluations/datasets",
                        json={"name": "unauthorized", "version": 1},
                    )
                ).status_code,
                401,
            )
            source_response = await client.post(
                "/v1/data/sources",
                headers=headers,
                json={"name": "制度", "kind": "file"},
            )
            self.assertEqual(source_response.status_code, 201)
            source_id = source_response.json()["id"]
            ingest_response = await client.post(
                "/v1/data/documents/text",
                headers=headers,
                json={
                    "source_id": source_id,
                    "document_key": "policy",
                    "name": "policy.txt",
                    "text": "差旅报销需要发票。",
                },
            )
            self.assertEqual(ingest_response.status_code, 202)
            process_response = await client.post(
                f"/v1/data/documents/{ingest_response.json()['version']['id']}/process",
                headers=headers,
                json={"job_id": ingest_response.json()["job_id"]},
            )
            self.assertEqual(process_response.status_code, 200)
            dataset_response = await client.post(
                "/v1/evaluations/datasets",
                headers=headers,
                json={"name": "回归集", "version": 1},
            )
            self.assertEqual(dataset_response.status_code, 201)
            dataset_id = dataset_response.json()["id"]
            case_response = await client.post(
                f"/v1/evaluations/datasets/{dataset_id}/cases",
                headers=headers,
                json={"prompt": "差旅报销需要什么？", "expected_answer": "需要发票。"},
            )
            self.assertEqual(case_response.status_code, 201)
            case_id = case_response.json()["id"]
            trace_response = await client.post(
                "/v1/evaluations/traces",
                headers=headers,
                json={
                    "case_id": case_id,
                    "target_version": "agent-v1",
                    "prompt": "差旅报销需要什么？",
                    "answer": "需要发票。",
                    "steps": [],
                },
            )
            self.assertEqual(trace_response.status_code, 202)
            run_response = await client.post(
                "/v1/evaluations/runs",
                headers=headers,
                json={"dataset_id": dataset_id, "target_version": "agent-v1"},
            )
            self.assertEqual(run_response.status_code, 201)
            self.assertEqual(
                (await client.get("/v1/data/sources", headers=headers)).status_code, 200
            )
            self.assertEqual(
                (
                    await client.get("/v1/evaluations/datasets", headers=headers)
                ).status_code,
                200,
            )
            self.assertEqual(
                (await client.get("/v1/evaluations/runs", headers=headers)).status_code,
                200,
            )

    async def test_docs_flag_controls_schema_and_ui_routes(self):
        """Apply the docs switch to the schema and both viewers, preserving auth."""
        for docs_enabled in (True, False):
            with self.subTest(docs_enabled=docs_enabled):
                app = create_app(
                    AppSettings(
                        database_path=":memory:",
                        auth_mode="header",
                        docs_enabled=docs_enabled,
                    ),
                    business_runtime=BusinessRuntime(CapabilityExecutor([])),
                )
                try:
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app), base_url="http://test"
                    ) as client:
                        expected_status = 200 if docs_enabled else 404
                        for route in ("/docs", "/redoc", "/openapi.json"):
                            self.assertEqual(
                                (await client.get(route)).status_code,
                                expected_status,
                                route,
                            )
                        self.assertEqual(
                            (await client.get("/health/live")).status_code, 200
                        )
                        self.assertEqual(
                            (await client.get("/v1/data/sources")).status_code, 401
                        )
                finally:
                    app.state.platform.database.close()

    async def test_readiness_returns_503_when_storage_is_down(self):
        app = create_app(AppSettings(database_path=":memory:", auth_mode="header"))
        app.state.platform.database.connection.close()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.get("/health/ready")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "storage is not ready")


if __name__ == "__main__":
    unittest.main()
