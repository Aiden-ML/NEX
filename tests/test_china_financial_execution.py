"""Verify Chinese financial routing, arithmetic, citations and authenticated API."""

import json
import os
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.china_finance import ChinaFinancialService
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import register_financial_capabilities
from agentic_rag.capabilities.finrobot import FinRobotCapabilityService
from agentic_rag.contracts import Principal
from agentic_rag.providers.china_finance import ChinaMarketBatch, ChinaStatementBatch
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime, build_business_runtime
from agentic_rag.runtime.config import AppSettings


def row(period="20250930", **values):
    return {"报告日": period, "币种": "CNY", "类型": "合并期末", **values}


class StatementSource:
    def __init__(self):
        self.calls = []
        self.closed = False
        self.market_calls = []
        self.market_rows = None
        self.rows = {
            "income": [
                row(营业收入=100, 营业成本=40, 净利润=20),
                row("20240930", 营业收入=80, 净利润=10),
                row("20220930", 营业收入=64),
            ],
            "balance": [
                row(资产总计=200, 负债合计=80, 流动资产合计=60, 流动负债合计=30)
            ],
            "cashflow": [
                row(
                    **{
                        "经营活动产生的现金流量净额": 18,
                        "购建固定资产、无形资产和其他长期资产所支付的现金": 3,
                    }
                )
            ],
        }

    async def statements(self, symbol):
        self.calls.append(symbol)
        return ChinaStatementBatch(self.rows, datetime(2025, 11, 1, tzinfo=UTC))

    async def close(self):
        self.closed = True

    async def market_data(self, symbol, as_of):
        self.market_calls.append((symbol, as_of))
        if self.market_rows is None:
            raise CapabilityError("upstream_unavailable", "private-provider-message")
        return ChinaMarketBatch(self.market_rows, datetime(2026, 11, 27, tzinfo=UTC))


class ChinaFinancialExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.source = StatementSource()
        self.china = ChinaFinancialService(self.source)

        def native_resources(context):
            raise AssertionError("Chinese requests must not open US provider resources")

        self.executor = CapabilityExecutor(
            register_financial_capabilities(
                FinRobotCapabilityService(), native_resources, china=self.china
            )
        )
        self.principal = Principal("tenant-cn", "analyst")

    async def test_auto_route_uses_cny_same_periods_and_native_cagr(self):
        result = await self.executor.execute(
            "financial_analysis", {"ticker": "600519.SH"}, self.principal
        )
        data = result.output.structured_data
        self.assertEqual(self.source.calls, ["sh600519"])
        self.assertFalse(self.source.market_calls)
        self.assertEqual(data["market"], "CN")
        self.assertEqual(data["currency"], "CNY")
        self.assertEqual(data["analysis"], "financial_statements")
        self.assertEqual(data["statements"]["income"]["period_basis"], "year_to_date")
        expected = {
            "revenue_growth_yoy": 0.25,
            "net_profit_growth_yoy": 1,
            "gross_margin": 0.6,
            "net_margin": 0.2,
            "liabilities_to_assets": 0.4,
            "current_ratio": 2,
            "operating_cash_to_net_profit": 0.9,
            "operating_cash_after_capex": 15,
        }
        for name, value in expected.items():
            self.assertAlmostEqual(data["metrics"][name], value)
        self.assertAlmostEqual(
            data["metrics"]["revenue_cagr_3y_same_period"], (100 / 64) ** (1 / 3) - 1
        )
        self.assertEqual(result.output.status, "success")
        self.assertEqual(len(result.output.evidence), 6)
        self.assertEqual(
            result.trace.evidence_ids, tuple(item.id for item in result.output.evidence)
        )
        self.assertTrue(
            all(
                item.metadata["run_id"] == result.run_id
                for item in result.output.evidence
            )
        )
        self.assertEqual(
            result.output.evidence[-1].metadata["source_evidence_ids"],
            [item.id for item in result.output.evidence[:-1]],
        )
        by_id = {item.id: json.loads(item.content) for item in result.output.evidence}
        dependencies = by_id[result.output.evidence[-1].id][
            "metric_source_evidence_ids"
        ]
        self.assertEqual(
            [by_id[item]["period_end"] for item in dependencies["revenue_growth_yoy"]],
            ["2025-09-30", "2024-09-30"],
        )
        self.assertEqual(
            [
                by_id[item]["values"]["revenue"]
                for item in dependencies["revenue_cagr_3y_same_period"]
            ],
            [100, 64],
        )
        self.assertEqual(
            sorted(data["comparison_income_statements"]), ["2022-09-30", "2024-09-30"]
        )

    async def test_unavailable_comparison_data_has_no_fabricated_source(self):
        self.source.rows["income"] = self.source.rows["income"][:1]
        result = await self.executor.execute(
            "financial_analysis", {"ticker": "600519"}, self.principal
        )
        self.assertEqual(len(result.output.evidence), 4)
        self.assertEqual(
            result.output.structured_data["comparison_income_statements"], {}
        )
        calculation = json.loads(result.output.evidence[-1].content)
        for name in (
            "revenue_growth_yoy",
            "net_profit_growth_yoy",
            "revenue_cagr_3y_same_period",
        ):
            self.assertIsNone(calculation["metrics"][name])
            self.assertEqual(calculation["metric_source_evidence_ids"][name], [])
        self.assertEqual(result.output.status, "partial")

    async def test_explicit_period_is_not_silently_replaced(self):
        with self.assertRaises(CapabilityError) as error:
            await self.executor.execute(
                "financial_analysis",
                {"ticker": "600519", "report_date": "2024-12-31"},
                self.principal,
            )
        self.assertEqual(error.exception.code, "data_unavailable")
        self.assertIsNotNone(error.exception.trace)

    async def test_optional_market_context_keeps_dates_units_and_trace_separate(self):
        self.source.market_rows = {
            "quotes": [{"date": "2026-11-26", "close": 1469}],
            "capital": [
                {
                    "证券代码": "600519",
                    "变动日期": "2026-06-30",
                    "公告日期": "2026-08-15",
                    "总股本": 125008.1601,
                }
            ],
            "yields": [
                {"曲线名称": "中债国债收益率曲线", "日期": "2026-11-26", "10年": 1.5912}
            ],
        }
        result = await self.executor.execute(
            "financial_analysis",
            {
                "ticker": "600519",
                "include_market_data": True,
                "market_date": "2026-11-27",
            },
            self.principal,
        )
        data = result.output.structured_data
        self.assertEqual(data["report_date"], "2025-09-30")
        self.assertEqual(data["market_context"]["quote"]["date"], "2026-11-26")
        self.assertEqual(data["market_context"]["capital"]["shares"], 1_250_081_601)
        self.assertAlmostEqual(data["market_context"]["treasury"]["rate"], 0.015912)
        sources = [
            e
            for e in result.output.evidence
            if e.metadata.get("purpose") == "market_context"
        ]
        self.assertEqual(len(sources), 3)
        self.assertEqual(
            data["market_context"]["source_evidence_ids"], [e.id for e in sources]
        )
        self.assertTrue(all(e.metadata["run_id"] == result.run_id for e in sources))
        self.assertEqual(result.output.status, "success")

    async def test_requested_market_failure_keeps_statements_and_reports_partial(self):
        result = await self.executor.execute(
            "financial_analysis",
            {"ticker": "600519", "include_market_data": True},
            self.principal,
        )
        self.assertEqual(result.output.status, "partial")
        self.assertIsNone(result.output.structured_data["market_context"])
        self.assertEqual(result.output.structured_data["metrics"]["gross_margin"], 0.6)
        self.assertNotIn("private-provider-message", str(result.output))

    async def test_market_mismatch_and_methods_reject_before_provider_access(self):
        for arguments in (
            {"ticker": "600519", "market": "US"},
            {"ticker": "AAPL", "market": "CN"},
            {"ticker": "600519.SZ"},
            {"ticker": "600519.INVALID"},
            {"ticker": "600519", "analysis": "valuation_analysis"},
            {"ticker": "600519", "report_date": "2025-09-29"},
            {"ticker": "600519", "report_date": "0001-03-31"},
            {"ticker": "600519", "market_date": "2026-11-27"},
            {
                "ticker": "600519",
                "include_market_data": True,
                "market_date": "1880-01-01",
            },
            {"ticker": "AAPL", "include_market_data": True},
        ):
            with self.assertRaises(CapabilityError):
                await self.executor.execute(
                    "financial_analysis", arguments, self.principal
                )
        self.assertFalse(self.source.calls)
        with self.assertRaises(CapabilityError):
            await self.executor.execute(
                "valuation_analysis", {"ticker": "600519.SH"}, self.principal
            )

    async def test_missing_and_zero_amounts_are_not_fabricated(self):
        self.source.rows["income"][0]["净利润"] = 0
        self.source.rows["income"][0]["营业成本"] = None
        self.source.rows["balance"][0]["负债合计"] = None
        result = await self.executor.execute(
            "financial_analysis", {"ticker": "600519"}, self.principal
        )
        metrics = result.output.structured_data["metrics"]
        self.assertEqual(result.output.status, "partial")
        self.assertEqual(metrics["net_margin"], 0)
        for name in (
            "gross_margin",
            "liabilities_to_assets",
            "operating_cash_to_net_profit",
        ):
            self.assertIsNone(metrics[name])
        json.loads(result.output.evidence[0].content)

    async def test_latest_common_period_is_explicitly_flagged_when_tables_lag(self):
        self.source.rows["balance"][0]["报告日"] = "20240930"
        self.source.rows["cashflow"][0]["报告日"] = "20240930"
        result = await self.executor.execute(
            "financial_analysis", {"ticker": "600519"}, self.principal
        )
        self.assertEqual(result.output.structured_data["report_date"], "2024-09-30")
        self.assertEqual(result.output.status, "partial")
        self.assertIn("Latest statement periods differ", result.output.warnings[0])

    async def test_authenticated_api_uses_same_router_and_missing_period_is_404(self):
        runtime = BusinessRuntime(self.executor, china_finance=self.china)
        secret = "test-secret"
        app = create_app(
            AppSettings(
                database_path=":memory:", auth_mode="bearer", auth_secret=secret
            ),
            business_runtime=runtime,
        )
        headers = {
            "Authorization": "Bearer "
            + HmacBearerAuthenticator(secret).create_token(self.principal)
        }
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            response = await client.post(
                "/v1/capabilities/financial_analysis/execute",
                headers=headers,
                json={"arguments": {"ticker": "600519", "market": "CN"}},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json()["output"]["structured_data"]["currency"], "CNY"
            )
            response = await client.post(
                "/v1/capabilities/financial_analysis/execute",
                headers=headers,
                json={"arguments": {"ticker": "600519", "report_date": "2024-12-31"}},
            )
            self.assertEqual(response.status_code, 404)
        self.assertTrue(self.source.closed)

    async def test_chinese_runtime_does_not_require_model_fmp_or_sec(self):
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("AGENTIC_RAG_")
        }
        environment["AGENTIC_RAG_CHINA_FINANCE_URL"] = "https://data.example"
        with patch.dict(
            os.environ,
            environment,
            clear=True,
        ):
            runtime = build_business_runtime()
        self.assertEqual(
            [item.name for item in runtime.executor.registrations()],
            ["financial_analysis"],
        )
        self.assertIsNone(runtime.agent)
        await runtime.close()
