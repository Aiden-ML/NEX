"""Native explicit peers: shared inputs, pre-I/O rejection and real step routing.

No external providers or paid models are used. The native pipeline test keeps
FinRobot's real runner and peer executor with fixture financial data, replacing
the target-data acquisition and omitting the narrative/artifact stages.
"""

import json
import os
import subprocess
import sys
import unittest
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fast_agent.tools.function_tool_loader import build_default_function_tool

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import (
    NativePeerComparisonInput,
    register_financial_capabilities,
)
from agentic_rag.capabilities.finrobot import (
    FINROBOT_CAPABILITIES,
    FinRobotCapabilityService,
    FinRobotPipelineRunner,
)
from agentic_rag.contracts import Principal
from agentic_rag.financial_data.native_peers import normalize_native_peer_request
from agentic_rag.providers.finrobot import FinRobotResources
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.tools.business import build_business_tools


class NativeResult:
    artifact_id = None

    def __init__(self, warnings=()):
        self.warnings = warnings
        self.structured_data = {
            "target_data": {"revenue": 100},
            "statistical_bench": {
                "peers": [{"ticker": symbol} for symbol in ("MSFT", "GOOGL", "AMZN")],
                "median_pe": 20.0,
            },
        }

    def format_summary(self):
        return "Fixture comparison report"

    def collect_warnings(self):
        return self.warnings


class RecordingRunner:
    def __init__(self, warnings=()):
        self.calls = []
        self.warnings = warnings

    async def run(self, key, *, ticker, deps, agents, **options):
        self.calls.append((key, ticker, options))
        return NativeResult(self.warnings)


class NativePeerComparisonTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.runner = RecordingRunner()
        self.resource_calls = []

        @asynccontextmanager
        async def resources(context):
            self.resource_calls.append(context.run_id)
            yield FinRobotResources(None, {})

        self.executor = CapabilityExecutor(
            register_financial_capabilities(
                FinRobotCapabilityService(self.runner), resources
            )
        )
        self.principal = Principal("native-peer-tenant", "analyst")
        self.arguments = {"ticker": " aapl ", "peers": ["msft", "GOOGL", " amzn "]}

    async def execute(self, name, arguments):
        if name == "financial_analysis":
            arguments = {"analysis": "peer_comparison", **arguments}
        return await self.executor.execute(name, arguments, self.principal)

    async def test_both_entries_forward_normalized_explicit_peers_and_keep_partial(
        self,
    ):
        self.runner.warnings = ("Optional source unavailable",)
        for name in ("peer_comparison", "financial_analysis"):
            with self.subTest(name=name):
                result = await self.execute(name, self.arguments)
                self.assertEqual(
                    self.runner.calls[-1],
                    ("comps", "AAPL", {"peers": ("MSFT", "GOOGL", "AMZN")}),
                )
                self.assertEqual(result.output.status, "partial")
                self.assertEqual(result.trace.status, "partial")
                self.assertIn("Optional source unavailable", result.output.warnings)
                self.assertEqual(
                    result.output.evidence[0].metadata["status"], "partial"
                )
                self.assertEqual(
                    result.output.structured_data["data"]["statistical_bench"][
                        "median_pe"
                    ],
                    20.0,
                )

    async def test_invalid_sets_fail_before_resources_for_both_entries(self):
        invalid = (
            {"peers": []},
            {"peers": ["MSFT", "GOOGL"]},
            {"peers": [f"PEER{index}" for index in range(11)]},
            {"peers": ["MSFT", "msft", "AMZN"]},
            {"peers": ["MSFT", "AAPL", "AMZN"]},
            {"ticker": "BRK.B", "peers": ["BRK-B", "MSFT", "AMZN"]},
            {"peers": ["BRK.B", "BRK-B", "AMZN"]},
            {"peers": ["MSFT", " ", "AMZN"]},
            {"peers": ["MSFT", "苹果", "AMZN"]},
            {"peers": ["MSFT", "AAPL;DROP", "AMZN"]},
            {"peers": ["MSFT", ".", "AMZN"]},
            {"peers": ["MSFT", "LONGTICKER1234", "AMZN"]},
            {"peers": ["MSFT", "600519.SH", "AMZN"]},
            {"peers": ["MSFT", "SH600519", "AMZN"]},
            {"peers": ["MSFT", "000858", "AMZN"]},
            {"peers": ["MSFT", "0700.HK", "AMZN"]},
            {"peers": ["MSFT", "RIO.L", "AMZN"]},
            {"peers": ["MSFT", "BMW.DE", "AMZN"]},
            {"ticker": "AAPL!"},
            {"peers": "MSFT,GOOGL,AMZN"},
            {"peers": ["MSFT", 123, "AMZN"]},
        )
        for name in ("peer_comparison", "financial_analysis"):
            for changes in invalid:
                with self.subTest(name=name, changes=changes):
                    with self.assertRaises(CapabilityError) as error:
                        await self.execute(name, {**self.arguments, **changes})
                    self.assertEqual(error.exception.code, "invalid_input")
        self.assertEqual(self.resource_calls, [])
        self.assertEqual(self.runner.calls, [])

    async def test_other_methods_never_swallow_peers_even_an_empty_list(self):
        for method in ("auto", *(item.name for item in FINROBOT_CAPABILITIES)):
            if method == "peer_comparison":
                continue
            for peers in ([], self.arguments["peers"]):
                for name in ("financial_analysis", method):
                    if name == "auto":
                        continue
                    with self.subTest(method=method, name=name, peers=peers):
                        arguments = {**self.arguments, "peers": peers}
                        if name == "financial_analysis":
                            arguments["analysis"] = method
                        with self.assertRaises(CapabilityError) as error:
                            await self.execute(name, arguments)
                        self.assertEqual(error.exception.code, "invalid_input")
        self.assertFalse(self.resource_calls)

    async def test_shared_schema_supports_typed_tools_and_authenticated_api(self):
        registrations = {item.name: item for item in self.executor.registrations()}
        self.assertIs(
            registrations["peer_comparison"].input_model, NativePeerComparisonInput
        )
        tools = {
            tool.__name__: tool
            for tool in build_business_tools(self.executor, self.principal)
        }
        for name in ("peer_comparison", "financial_analysis"):
            self.assertIs(
                tools[name].__annotations__["request"], registrations[name].input_model
            )
            tool = build_default_function_tool(tools[name])
            arguments = dict(self.arguments)
            if name == "financial_analysis":
                arguments["analysis"] = "peer_comparison"
            await tool.run({"request": arguments})
            self.assertEqual(
                self.runner.calls[-1][2]["peers"], ("MSFT", "GOOGL", "AMZN")
            )

        secret = "native-peer-test-secret"
        app = create_app(
            AppSettings(
                database_path=":memory:", auth_mode="bearer", auth_secret=secret
            ),
            business_runtime=BusinessRuntime(self.executor),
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
            catalog = (await client.get("/v1/capabilities", headers=headers)).json()
            self.assertIn("peers", json.dumps(catalog))
            for name in ("peer_comparison", "financial_analysis"):
                arguments = dict(self.arguments)
                if name == "financial_analysis":
                    arguments["analysis"] = "peer_comparison"
                response = await client.post(
                    f"/v1/capabilities/{name}/execute",
                    headers=headers,
                    json={"arguments": arguments},
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["output"]["status"], "success")
                count = len(self.resource_calls)
                response = await client.post(
                    f"/v1/capabilities/{name}/execute",
                    headers=headers,
                    json={"arguments": {**arguments, "peers": ["MSFT"]}},
                )
                self.assertEqual(response.status_code, 422)
                self.assertEqual(len(self.resource_calls), count)

    async def test_default_calls_keep_legacy_runner_signature(self):
        class LegacyRunner:
            async def run(self, key, *, ticker, deps, agents):
                return NativeResult()

        service = FinRobotCapabilityService(LegacyRunner())
        for capability in ("peer_comparison", "valuation_analysis"):
            result = await service.execute(
                capability, ticker="aapl", deps=None, agents={}
            )
            self.assertEqual(result.ticker, "AAPL")
        for name in ("peer_comparison", "financial_analysis"):
            await self.execute(name, {"ticker": "AAPL"})
            self.assertEqual(self.runner.calls[-1][2], {})

    async def test_service_rejects_invalid_peers_and_wrong_methods_before_runner(self):
        service = FinRobotCapabilityService(self.runner)
        for name, peers in (
            ("valuation_analysis", ("MSFT", "GOOGL", "AMZN")),
            ("peer_comparison", ()),
        ):
            with self.assertRaises(ValueError):
                await service.execute(
                    name, ticker="AAPL", deps=None, agents={}, peers=peers
                )
        self.assertFalse(self.runner.calls)
        await service.execute(
            "trading_comps",
            ticker="AAPL",
            deps=None,
            agents={},
            peers=("MSFT", "GOOGL", "AMZN"),
        )
        self.assertEqual(self.runner.calls[-1][0], "comps")

    async def test_share_classes_same_foreign_market_and_native_bounds(self):
        from finrobot.engine.pipelines._helpers import (
            _PEER_COMP_INPUT_MAX,
            _PEER_COMP_SET_MIN,
        )

        self.assertEqual((_PEER_COMP_SET_MIN, _PEER_COMP_INPUT_MAX), (3, 10))
        for target, peers, expected in (
            ("brk.b", ("bf.b", "MSFT", "AMZN"), ("BRK-B", ("BF-B", "MSFT", "AMZN"))),
            (
                "RIO.L",
                ("SHEL.L", "BP.L", "ULVR.L"),
                ("RIO.L", ("SHEL.L", "BP.L", "ULVR.L")),
            ),
        ):
            self.assertEqual(normalize_native_peer_request(target, peers), expected)
        with self.assertRaises(CapabilityError):
            await self.execute(
                "financial_analysis",
                {
                    "ticker": "RIO.L",
                    "market": "US",
                    "peers": ["BP.L", "SHEL.L", "ULVR.L"],
                },
            )
        for count in (3, 10):
            peers = [f"PEER{index}" for index in range(count)]
            await self.execute("peer_comparison", {"ticker": "AAPL", "peers": peers})
            self.assertEqual(len(self.runner.calls[-1][2]["peers"]), count)

    async def test_native_runner_omits_peers_keyword_by_default(self):
        pipeline = SimpleNamespace(execute=AsyncMock(return_value=NativeResult()))
        with patch(
            "finrobot.engine.pipelines.registry.get_pipeline_spec",
            return_value=SimpleNamespace(factory=lambda agents: pipeline),
        ):
            await FinRobotPipelineRunner().run(
                "comps", ticker="AAPL", deps=None, agents={}
            )
        pipeline.execute.assert_awaited_once_with(None, "AAPL")

    async def test_real_native_runner_and_peer_step_bypass_automatic_candidates(self):
        from finrobot.engine.data.interface import ProviderError
        from finrobot.engine.data.normalize.contracts import (
            NormalizedFinancials,
            Provenance,
        )
        from finrobot.engine.data.types import DataType
        from finrobot.engine.models.financial import (
            BalanceSheet,
            FinancialData,
            IncomeStatement,
            MarketData,
            StepOutput,
            ValuationMetrics,
        )
        from finrobot.engine.pipelines.comps import create_comps_pipeline

        now = datetime.now(UTC)
        calls = []

        async def fetch_canonical(kind, ticker):
            calls.append((kind, ticker))
            if kind != DataType.FINANCIALS:
                raise ProviderError("Fixture has no forward estimates")
            return NormalizedFinancials(
                ticker=ticker,
                revenue=100,
                ebitda=20,
                net_income=10,
                market_cap=200,
                total_debt=30,
                total_cash=5,
                current_price=20,
                shares_outstanding=10,
                as_of=now,
                provenance=Provenance(provider="fixture", as_of=now, fetched_at=now),
            )

        async def fetch(kind, ticker):
            calls.append((kind, ticker))
            self.assertEqual(kind, DataType.XBRL_FACTS)
            return SimpleNamespace(data={})

        async def target_data(
            agent, deps, prompt, structured_context, ticker, **options
        ):
            self.assertEqual(options["peers"], ["MSFT", "GOOGL", "AMZN"])
            target = FinancialData(
                ticker=ticker,
                income=IncomeStatement(revenue=100, ebitda=20, net_income=10),
                balance=BalanceSheet(total_debt=30, total_cash=5),
                market=MarketData(
                    current_price=10, shares_outstanding=10, market_cap=100
                ),
                valuation=ValuationMetrics(enterprise_value=125),
                data_source="fixture",
                timestamp=now,
            )
            return StepOutput(text="Fixture target", structured=target)

        pipeline = create_comps_pipeline(
            {"data": None, "analysis": None, "report": None}
        )
        pipeline.steps = pipeline.steps[:2]
        pipeline.steps[0].executor = target_data
        pipeline.steps[0].required_data = []
        pipeline.max_retries = 0
        pipeline.artifact_builder = None
        deps = SimpleNamespace(
            data_layer=SimpleNamespace(fetch_canonical=fetch_canonical, fetch=fetch),
            settings=SimpleNamespace(fmp_api_key=""),
            skill_runtime=None,
            artifact_store=None,
        )
        candidates = AsyncMock(
            side_effect=AssertionError("Automatic selection must be bypassed")
        )
        with (
            patch(
                "finrobot.engine.pipelines.registry.get_pipeline_spec",
                return_value=SimpleNamespace(factory=lambda agents: pipeline),
            ),
            patch(
                "finrobot.engine.pipelines._helpers._deterministic_select_peers",
                candidates,
            ),
        ):
            result = await FinRobotCapabilityService().execute(
                "peer_comparison",
                ticker="AAPL",
                peers=("MSFT", "GOOGL", "AMZN"),
                deps=deps,
                agents={},
            )
        candidates.assert_not_awaited()
        comps = result.structured_data["statistical_bench"]
        self.assertEqual(
            [peer.ticker for peer in comps.peers], ["MSFT", "GOOGL", "AMZN"]
        )
        self.assertAlmostEqual(comps.median_pe, 20.0)
        self.assertEqual(
            [ticker for kind, ticker in calls if kind == DataType.FINANCIALS],
            ["MSFT", "GOOGL", "AMZN"],
        )
        self.assertFalse(any(kind == DataType.PEER_CANDIDATES for kind, _ in calls))

    def test_china_only_registration_and_peer_validation_never_import_finrobot(self):
        code = """
import builtins
original_import = builtins.__import__
def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0 and (name == 'finrobot' or name.startswith('finrobot.')):
        raise AssertionError('China-only validation imported FinRobot')
    return original_import(name, globals, locals, fromlist, level)
builtins.__import__ = guarded_import
from agentic_rag.capabilities.finance import FinancialAnalysisInput, register_financial_capabilities
from agentic_rag.capabilities.china_finance import ChinaFinancialService
entries = register_financial_capabilities(None, None, china=ChinaFinancialService(None))
assert len(entries) == 1
for peers in (['000858'], ['000858', '000568', '600809', '600779', '000799']):
    request = FinancialAnalysisInput(ticker='600519', analysis='peer_comparison', peers=peers, report_date='2024-12-31')
    assert len(request.peers) == len(peers)
"""
        completed = subprocess.run(
            [sys.executable, "-B", "-c", code],
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_provider_first_import_has_no_cycle(self):
        completed = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import agentic_rag.providers.finrobot; import agentic_rag.capabilities.finance",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
