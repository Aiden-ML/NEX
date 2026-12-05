"""Real SQLite/source processing with an explicit synthesis stub, never paid-model proof."""

import asyncio
import io
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fast_agent.types import LlmStopReason
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from agentic_rag.agent.service import AgentExecution, AgentService
from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityOutput,
    CapabilityRegistration,
)
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.model_scope import (
    BusinessModelScope,
    business_model_scope,
)
from agentic_rag.contracts import AgentResponse, Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import (
    SQLiteDatabase,
    SQLiteDataPlatformStore,
    SQLiteIndexPublisher,
)
from agentic_rag.providers.model import ModelConnection
from agentic_rag.runtime.local_business import register_local_business


def statement_report():
    """A complete, explicitly synthetic statement source; not a market fixture."""

    def row(period="2025-12-31", **values):
        return {"报告日": period, "币种": "CNY", "类型": "合并年度", **values}

    return {
        "schema": "nex.local-financial-statements.v1",
        "company": "QA SyntheticCo",
        "synthetic": True,
        "currency": "CNY",
        "amount_unit": "yuan",
        "reporting_basis": "consolidated",
        "statements": {
            "income": [
                row(营业收入=1200000, 营业成本=720000, 净利润=180000),
                row("2024-12-31", 营业收入=1000000, 净利润=140000),
                row("2022-12-31", 营业收入=800000),
            ],
            "balance": [
                row(
                    资产总计=2000000,
                    负债合计=800000,
                    流动资产合计=600000,
                    流动负债合计=300000,
                )
            ],
            "cashflow": [
                row(
                    **{
                        "经营活动产生的现金流量净额": 240000,
                        "购建固定资产、无形资产和其他长期资产所支付的现金": 80000,
                    }
                )
            ],
        },
    }


def report_pdf():
    """Produce two actual extractable pages so page provenance comes from the parser."""
    writer = PdfWriter()
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )
    for text in (
        "QA SyntheticCo 2025 Annual Report SYNTHETIC QA Revenue 1200000 CNY",
        "SYNTHETIC QA Cash flow 240000 CNY Capex 80000 CNY",
    ):
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 10 Tf 40 700 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()


class LocalBusinessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = SQLiteDatabase(Path(temporary.name) / "local-business.db")
        self.addCleanup(self.db.close)
        self.data = DataPlatformService(
            SQLiteDataPlatformStore(self.db), SQLiteIndexPublisher(self.db)
        )
        self.owner, self.reader = (
            Principal("tenant", "owner"),
            Principal("tenant", "reader"),
        )
        self.source = self.data.register_source(
            self.owner, name="Synthetic QA", kind=SourceKind.FILE
        )
        self.executor = CapabilityExecutor((), max_concurrency=1)
        register_local_business(self.executor, self.data)
        self.calls = []

    def publish(self, text, name="QA SyntheticCo 2025 statement.txt"):
        version, job = self.data.ingest_text(
            self.owner,
            source_id=self.source.id,
            document_key=name,
            name=name,
            text=text,
        )
        return self.data.process_document(self.owner, version.id, job)

    async def synthesize(self, message, evidence):
        self.calls.append((message, evidence))
        return AgentExecution(
            "stub-analysis",
            AgentResponse(f"Stub analysis [证据:{evidence[0].id}]", evidence),
            "success",
            17,
            9,
        )

    def scope(self, principal=None):
        return business_model_scope(
            BusinessModelScope(
                principal or self.owner, "selected-model-test", self.synthesize
            )
        )

    async def test_financial_report_uses_existing_calculations_and_local_provenance(
        self,
    ):
        report = statement_report()
        raw = json.dumps(report, ensure_ascii=False)
        version = self.publish(raw)
        self.assertEqual(raw, version.cleaned_text)
        with self.scope():
            result = await self.executor.execute(
                "financial_analysis", {"document_version_id": version.id}, self.owner
            )
        data = result.output.structured_data
        self.assertEqual(data["model_connection_id"], "selected-model-test")
        self.assertEqual(data["report_date"], "2025-12-31")
        self.assertAlmostEqual(data["metrics"]["gross_margin"], 0.4)
        self.assertAlmostEqual(data["metrics"]["revenue_growth_yoy"], 0.2)
        self.assertEqual(data["metrics"]["current_ratio"], 2)
        self.assertEqual(data["metrics"]["operating_cash_after_capex"], 160000)
        self.assertTrue(data["synthetic"])
        self.assertEqual(
            result.output.evidence[0].metadata["document_version_id"], version.id
        )
        self.assertIsNone(result.output.evidence[0].source_url)
        self.assertIn("SYNTHETIC", self.calls[0][0])
        self.assertIn("600-900字", self.calls[0][0])
        self.assertIn("不要重新抄录三张报表", self.calls[0][0])
        self.assertEqual(
            data["model_usage"], {"prompt_tokens": 17, "completion_tokens": 9}
        )

    async def test_annual_report_uses_real_pdf_pages_and_refuses_wrong_year(self):
        version, job = self.data.ingest_file(
            self.owner,
            source_id=self.source.id,
            document_key="annual",
            name="QA SyntheticCo 2025 Annual Report.pdf",
            content=report_pdf(),
            content_type="application/pdf",
        )
        version = self.data.process_document(self.owner, version.id, job)
        with self.scope():
            result = await self.executor.execute(
                "annual_report_analysis",
                {
                    "company": "QA SyntheticCo",
                    "year": 2025,
                    "document_version_id": version.id,
                },
                self.owner,
            )
            mismatch = await self.executor.execute(
                "annual_report_analysis",
                {
                    "company": "QA SyntheticCo",
                    "year": 2024,
                    "document_version_id": version.id,
                },
                self.owner,
            )
        self.assertEqual(
            {item.metadata["pageNum"] for item in result.output.evidence}, {1, 2}
        )
        self.assertEqual(result.output.status, "success")
        self.assertEqual(mismatch.output.status, "partial")
        self.assertIn(
            "requested annual-report year", " ".join(mismatch.output.warnings)
        )

    async def test_research_scope_and_decision_preserve_source_bounds_without_model_recursion(
        self,
    ):
        version = self.publish(
            "SYNTHETIC QA budget 160000 CNY. Option A costs 200000; option B costs 120000.",
            "QA SyntheticCo budget.txt",
        )
        with self.scope():
            result = await asyncio.wait_for(
                self.executor.execute(
                    "decision_support",
                    {
                        "topic": "QA SyntheticCo budget",
                        "document_version_ids": [version.id],
                        "options": ["A", "B"],
                        "constraints": ["No borrowing"],
                    },
                    self.owner,
                ),
                2,
            )
            web = await self.executor.execute(
                "research",
                {"topic": "QA SyntheticCo budget", "scope": "web"},
                self.owner,
            )
            combined = await self.executor.execute(
                "research",
                {"topic": "QA SyntheticCo budget", "scope": "all"},
                self.owner,
            )
        self.assertFalse(result.output.structured_data["valuation_performed"])
        self.assertIn("No borrowing", self.calls[0][0])
        self.assertEqual(web.output.evidence, ())
        self.assertEqual(web.output.status, "partial")
        self.assertIn(
            "External research is not configured", " ".join(combined.output.warnings)
        )
        self.assertEqual(len(self.calls), 2)

    async def test_acl_scope_revocation_and_superseded_sources_cannot_return_analysis(
        self,
    ):
        version = self.publish(json.dumps(statement_report(), ensure_ascii=False))
        for principal in (self.reader, Principal("foreign", "owner")):
            with self.scope(principal), self.assertRaises(CapabilityError):
                await self.executor.execute(
                    "financial_analysis", {"document_version_id": version.id}, principal
                )
        self.assertEqual(self.calls, [])
        self.data.access.grant(
            self.owner, version, self.reader.user_id, AccessRole.READER
        )

        async def revoke(message, evidence):
            self.data.access.revoke(self.owner, version, self.reader.user_id)
            return await self.synthesize(message, evidence)

        with (
            business_model_scope(BusinessModelScope(self.reader, "selected", revoke)),
            self.assertRaises(CapabilityError) as failure,
        ):
            await self.executor.execute(
                "financial_analysis", {"document_version_id": version.id}, self.reader
            )
        self.assertEqual(failure.exception.code, "access_denied")
        with self.scope(self.reader), self.assertRaises(CapabilityError):
            await self.executor.execute(
                "financial_analysis", {"document_version_id": version.id}, self.owner
            )

        async def supersede(message, evidence):
            replacement, job = self.data.rebuild_document(self.owner, version.id)
            self.data.process_document(self.owner, replacement.id, job)
            return await self.synthesize(message, evidence)

        with (
            business_model_scope(BusinessModelScope(self.owner, "selected", supersede)),
            self.assertRaises(CapabilityError) as failure,
        ):
            await self.executor.execute(
                "financial_analysis", {"document_version_id": version.id}, self.owner
            )
        self.assertEqual(failure.exception.code, "access_denied")

    async def test_model_revocation_during_synthesis_suppresses_protected_analysis(
        self,
    ):
        version = self.publish(json.dumps(statement_report(), ensure_ascii=False))
        allowed = True

        def authorize():
            if not allowed:
                raise CapabilityError("access_denied", "Model access revoked")

        async def revoke_model(message, evidence):
            nonlocal allowed
            allowed = False
            return await self.synthesize(message, evidence)

        with (
            business_model_scope(
                BusinessModelScope(self.owner, "selected", revoke_model, authorize)
            ),
            self.assertRaises(CapabilityError) as failure,
        ):
            await self.executor.execute(
                "financial_analysis", {"document_version_id": version.id}, self.owner
            )
        self.assertEqual(failure.exception.code, "access_denied")

    async def test_invalid_reports_and_model_identity_injection_fail_before_synthesis(
        self,
    ):
        invalid = self.publish('{"amount":1440}')
        cases = [
            {"document_version_id": invalid.id},
            {"document_version_id": invalid.id, "ticker": "AAPL"},
            {"document_version_id": invalid.id, "analysis": "valuation_analysis"},
            {"document_version_id": invalid.id, "model_connection_id": "attacker"},
        ]
        for arguments in cases:
            with self.scope(), self.assertRaises(CapabilityError):
                await self.executor.execute("financial_analysis", arguments, self.owner)
        self.assertEqual(self.calls, [])

        for content in (
            json.dumps(statement_report(), ensure_ascii=False).replace(
                '"company": "QA SyntheticCo"',
                '"company": "QA SyntheticCo", "company": "discarded"',
            ),
            json.dumps(statement_report(), ensure_ascii=False).replace(
                "1200000", "NaN", 1
            ),
        ):
            invalid = self.publish(content, "Malformed statement JSON.txt")
            with self.scope(), self.assertRaises(CapabilityError) as failure:
                await self.executor.execute(
                    "financial_analysis",
                    {"document_version_id": invalid.id},
                    self.owner,
                )
            self.assertEqual(failure.exception.code, "invalid_report")
        self.assertEqual(self.calls, [])

    async def test_existing_security_handler_is_not_replaced_by_local_document_data(
        self,
    ):
        calls = []

        async def legacy(request, context):
            calls.append((request.ticker, context.principal))
            return CapabilityOutput(summary="Native fixture route")

        from agentic_rag.capabilities.finance import FinancialAnalysisInput

        executor = CapabilityExecutor(
            (
                CapabilityRegistration(
                    "financial_analysis", "Legacy", FinancialAnalysisInput, legacy
                ),
            )
        )
        register_local_business(executor, self.data)
        result = await executor.execute(
            "financial_analysis",
            {"ticker": "AAPL", "analysis": "earnings_analysis"},
            self.owner,
        )
        self.assertEqual(result.output.summary, "Native fixture route")
        self.assertEqual(calls, [("AAPL", self.owner)])

    async def test_parent_business_call_uses_tool_free_native_child_without_nested_lock(
        self,
    ):
        """Exercise the real NativeAgent invocation inside an occupied parent lock/semaphore."""
        version = self.publish(
            "SYNTHETIC QA budget 160000 CNY; option B costs 120000.",
            "QA SyntheticCo budget.txt",
        )
        owner = self
        options_by_name, child_messages, capability_results = {}, [], []

        class Upstream:
            usage_accumulator = None

            def __init__(self, options):
                self.options = options

            async def generate(self, message):
                if self.options["name"] == "nex_evidence_analyst":
                    owner.assertEqual(self.options["function_tools"], [])
                    child_messages.append(message)
                    evidence = owner.data.published_chunks(owner.owner, version.id)[
                        0
                    ].id
                    answer = f"Synthetic option B leaves 40000 CNY [证据:{evidence}]"
                else:
                    research = next(
                        tool
                        for tool in self.options["function_tools"]
                        if tool.__name__ == "research"
                    )
                    result = await research(
                        research.__annotations__["request"](
                            topic="QA SyntheticCo budget", scope="internal"
                        )
                    )
                    capability_results.append(result)
                    answer = result["output"]["summary"]
                return SimpleNamespace(
                    all_text=lambda: answer, stop_reason=LlmStopReason.END_TURN
                )

        class Fast:
            context = None

            def __init__(self, *_args, **_kwargs):
                pass

            def agent(self, **options):
                options_by_name[options["name"]] = options
                return lambda function: function

            @asynccontextmanager
            async def run(self):
                yield {
                    name: Upstream(options) for name, options in options_by_name.items()
                }

        async def bind(child, application, _context):
            child.agent = application[child.name]

        lock = asyncio.Lock()
        service = AgentService(
            self.executor,
            ModelConnection("https://provider.example/v1", "model", "private"),
            execution_lock=lock,
            model_connection_id="chosen-by-host",
        )
        with (
            patch("agentic_rag.agent.service.FastAgent", Fast),
            patch("agentic_rag.agent.native.NativeAgent.bind", bind),
        ):
            result = await asyncio.wait_for(
                service.ask("Research this budget", self.owner), 2
            )
        self.assertEqual(result.status, "success")
        self.assertEqual(len(child_messages), 1)
        self.assertIn("160000", child_messages[0])
        self.assertEqual(
            capability_results[0]["output"]["structured_data"]["model_connection_id"],
            "chosen-by-host",
        )
        self.assertFalse(lock.locked())

    async def test_direct_business_call_does_not_bypass_unavailable_account_model(self):
        """A revoked saved default cannot be replaced by a wider deployment fallback."""
        from agentic_rag.api.business import CapabilityCall, create_business_router
        from agentic_rag.runtime.business import BusinessRuntime

        class Models:
            def selection(self, _principal):
                return {"selected_id": None, "unavailable_default": True}

            def agent(self, _principal):
                raise AssertionError("No usable account model should be requested")

        router = create_business_router(
            BusinessRuntime(self.executor, agent=object()),
            lambda: self.owner,
            models=Models(),
        )
        execute = next(
            route.endpoint for route in router.routes if route.path.endswith("/execute")
        )
        version = self.publish(json.dumps(statement_report(), ensure_ascii=False))
        with self.assertRaises(CapabilityError) as failure:
            await execute(
                "financial_analysis",
                CapabilityCall(arguments={"document_version_id": version.id}),
                self.owner,
            )
        self.assertEqual(failure.exception.code, "not_configured")

    async def test_native_output_length_retains_answer_and_records_partial_reason(self):
        """Provider maxTokens must retain evidence and never become a completed child."""
        from agentic_rag.agent.native import NativeAgent
        from agentic_rag.contracts import Evidence

        async def generate(_message):
            return SimpleNamespace(
                all_text=lambda: "保留的部分分析 [证据:source] - 销",
                stop_reason=LlmStopReason.MAX_TOKENS,
            )

        child = NativeAgent(
            CapabilityExecutor(()),
            ModelConnection("https://provider.example/v1", "model", "private"),
            128,
            1,
            self.owner,
            "analyst",
            "Use evidence",
        )
        child.agent = SimpleNamespace(usage_accumulator=None, generate=generate)
        execution = await child.invoke(
            "Analyze", evidence=(Evidence("source", "Report", "Values"),)
        )
        self.assertEqual(execution.status, "partial")
        self.assertTrue(execution.response.answer.endswith("- 销"))
        self.assertEqual(execution.response.stop_reason, "maxTokens")
        self.assertEqual(
            execution.response.trace[-1].metadata["stop_reason"], "maxTokens"
        )
        self.assertIn("truncated", " ".join(execution.warnings))

    async def test_business_output_length_cannot_be_hidden_by_success_flag(self):
        """The explicit provider stop reason remains authoritative in capability output."""
        version = self.publish(json.dumps(statement_report(), ensure_ascii=False))

        async def incomplete(_message, evidence):
            return AgentExecution(
                "bounded-analysis",
                AgentResponse(
                    "部分分析 [证据:" + evidence[0].id + "] - 销",
                    evidence,
                    stop_reason="maxTokens",
                ),
                "success",
                17,
                128,
            )

        with business_model_scope(
            BusinessModelScope(self.owner, "selected", incomplete)
        ):
            result = await self.executor.execute(
                "financial_analysis", {"document_version_id": version.id}, self.owner
            )
        self.assertEqual(result.output.status, "partial")
        self.assertEqual(
            result.output.structured_data["analysis_stop_reason"], "maxTokens"
        )
        self.assertIn("truncated", " ".join(result.output.warnings))
        self.assertTrue(result.output.summary.endswith("- 销"))
