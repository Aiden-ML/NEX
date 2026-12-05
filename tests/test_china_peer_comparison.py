"""Validate peer period alignment, sample accounting, evidence and API routing."""

import copy
import json
import unittest
from datetime import UTC, datetime

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.china_finance import ChinaFinancialService
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import register_financial_capabilities
from agentic_rag.contracts import Principal
from agentic_rag.providers.china_finance import ChinaStatementBatch
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


def statement(**values):
    return {"报告日": "20241231", "币种": "CNY", "类型": "合并期末", **values}


class PeerSource:
    def __init__(self):
        self.calls = []
        self.failed = set()
        self.rows = {
            "income": [
                statement(营业收入=100, 营业成本=40, 净利润=20),
                {**statement(营业收入=80, 净利润=10), "报告日": "20231231"},
                {**statement(营业收入=64), "报告日": "20211231"},
            ],
            "balance": [
                statement(资产总计=200, 负债合计=80, 流动资产合计=60, 流动负债合计=30)
            ],
            "cashflow": [
                statement(
                    **{
                        "经营活动产生的现金流量净额": 18,
                        "购建固定资产、无形资产和其他长期资产所支付的现金": 3,
                    }
                )
            ],
        }
        self.closed = False

    async def statements(self, symbol):
        self.calls.append(symbol)
        if symbol in self.failed:
            raise CapabilityError("upstream_unavailable", "private-source-error")
        rows = copy.deepcopy(self.rows)
        rows["income"][0]["营业成本"] = {
            "sh600519": 40,
            "sz000858": 60,
            "sz000568": 80,
        }[symbol]
        return ChinaStatementBatch(rows, datetime(2026, 11, 27, tzinfo=UTC))

    async def close(self):
        self.closed = True


class ChinaPeerComparisonTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.source = PeerSource()
        self.service = ChinaFinancialService(self.source)
        self.executor = CapabilityExecutor(
            register_financial_capabilities(None, None, china=self.service)
        )
        self.principal = Principal("peer-tenant", "analyst")
        self.arguments = {
            "ticker": "600519",
            "analysis": "peer_comparison",
            "peers": ["000858", "000568.SZ"],
            "report_date": "2024-12-31",
        }

    async def test_only_peers_contribute_to_medians_with_full_trace_and_sources(self):
        result = await self.executor.execute(
            "financial_analysis", self.arguments, self.principal
        )
        data = result.output.structured_data
        gross = data["benchmarks"]["gross_margin"]
        self.assertAlmostEqual(gross["peer_median"], 0.3)
        self.assertAlmostEqual(gross["target_minus_peer_median"], 0.3)
        self.assertEqual(gross["peer_sample_size"], 2)
        self.assertEqual(gross["contributing_tickers"], ["000858.SZ", "000568.SZ"])
        self.assertEqual(self.source.calls, ["sh600519", "sz000858", "sz000568"])
        self.assertEqual(data["report_date"], "2024-12-31")
        self.assertEqual(data["currency"], "CNY")
        self.assertEqual(result.output.status, "success")
        self.assertEqual(len(result.output.evidence), 19)
        self.assertTrue(
            all(e.metadata["run_id"] == result.run_id for e in result.output.evidence)
        )
        self.assertEqual(
            set(result.trace.evidence_ids), {e.id for e in result.output.evidence}
        )
        benchmark = result.output.evidence[-1]
        self.assertEqual(
            benchmark.metadata["source_evidence_ids"],
            [e.id for e in result.output.evidence[:-1]],
        )
        self.assertEqual(
            json.loads(benchmark.content)["peer_selection"], "caller_selected"
        )

    async def test_unavailable_peers_degrade_and_never_become_zero_samples(self):
        self.source.failed.add("sz000858")
        result = await self.executor.execute(
            "financial_analysis", self.arguments, self.principal
        )
        data = result.output.structured_data
        self.assertEqual(result.output.status, "partial")
        self.assertEqual(data["companies"][1]["error_code"], "upstream_unavailable")
        self.assertNotIn("private-source-error", str(result.output))
        self.assertEqual(data["benchmarks"]["gross_margin"]["peer_sample_size"], 1)
        self.assertAlmostEqual(data["benchmarks"]["gross_margin"]["peer_median"], 0.2)
        self.source.failed.add("sz000568")
        result = await self.executor.execute(
            "financial_analysis", self.arguments, self.principal
        )
        self.assertIsNone(
            result.output.structured_data["benchmarks"]["gross_margin"]["peer_median"]
        )

    async def test_missing_metric_is_excluded_with_coverage_warning(self):
        self.source.rows["cashflow"][0][
            "购建固定资产、无形资产和其他长期资产所支付的现金"
        ] = None
        result = await self.executor.execute(
            "financial_analysis", self.arguments, self.principal
        )
        metric = result.output.structured_data["benchmarks"][
            "operating_cash_after_capex"
        ]
        self.assertEqual(metric["peer_sample_size"], 0)
        self.assertIsNone(metric["peer_median"])
        self.assertEqual(result.output.status, "partial")

    async def test_invalid_sets_and_dates_fail_before_network(self):
        for changes in (
            {"peers": []},
            {"peers": ["600519.SH"]},
            {"peers": ["000858", "SZ000858"]},
            {"peers": ["AAPL"]},
            {"peers": ["000858"] * 6},
            {"report_date": None},
            {"report_date": "2024-11-30"},
            {"include_market_data": True},
            {"ticker": "AAPL", "market": "US"},
            {"analysis": "financial_statements"},
        ):
            with self.assertRaises(CapabilityError):
                await self.executor.execute(
                    "financial_analysis", {**self.arguments, **changes}, self.principal
                )
        self.assertFalse(self.source.calls)

    async def test_primary_failure_is_not_replaced_by_a_peer(self):
        self.source.failed.add("sh600519")
        with self.assertRaises(CapabilityError) as error:
            await self.executor.execute(
                "financial_analysis", self.arguments, self.principal
            )
        self.assertEqual(error.exception.code, "upstream_unavailable")
        self.assertEqual(self.source.calls, ["sh600519"])

    async def test_authenticated_api_uses_shared_peer_registration(self):
        secret = "peer-test-secret"
        app = create_app(
            AppSettings(
                database_path=":memory:", auth_mode="bearer", auth_secret=secret
            ),
            business_runtime=BusinessRuntime(self.executor, china_finance=self.service),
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
                json={"arguments": self.arguments},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json()["output"]["structured_data"]["analysis"],
                "peer_comparison",
            )
        self.assertTrue(self.source.closed)
