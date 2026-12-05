import unittest

from agentic_rag.capabilities.finrobot import (
    FinRobotCapabilityService,
    build_finrobot_tools,
)


class FakePipelineResult:
    artifact_id = "art_test"

    def __init__(self):
        self.structured_data = {"value": 123}

    def format_summary(self):
        return "summary"

    def collect_warnings(self):
        return ["warning"]


class FakeRunner:
    def __init__(self):
        self.calls = []

    async def run(self, pipeline_key, *, ticker, deps, agents):
        self.calls.append((pipeline_key, ticker, deps, agents))
        return FakePipelineResult()


class FinRobotCapabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_business_name_routes_to_pipeline_key(self):
        runner = FakeRunner()
        service = FinRobotCapabilityService(runner)

        result = await service.execute(
            "valuation_analysis", ticker="aapl", deps="deps", agents={}
        )

        self.assertEqual(result.capability, "valuation_analysis")
        self.assertEqual(result.ticker, "AAPL")
        self.assertEqual(runner.calls[0][0:2], ("dcf", "AAPL"))

    async def test_alias_resolves_to_canonical_capability(self):
        runner = FakeRunner()
        service = FinRobotCapabilityService(runner)

        result = await service.execute(
            "competitor_analysis", ticker="MSFT", deps=None, agents={}
        )

        self.assertEqual(result.capability, "peer_comparison")
        self.assertEqual(runner.calls[0][0], "comps")

    async def test_tools_use_canonical_business_names(self):
        service = FinRobotCapabilityService(FakeRunner())
        tools = build_finrobot_tools(service, deps=None, agents={})

        self.assertEqual(
            {tool.__name__ for tool in tools},
            {
                "equity_research_report",
                "valuation_analysis",
                "peer_comparison",
                "earnings_analysis",
                "investment_committee_memo",
                "buyout_analysis",
                "dividend_valuation",
            },
        )

    async def test_business_tool_emits_trace(self):
        traces = []
        service = FinRobotCapabilityService(FakeRunner())
        tools = build_finrobot_tools(
            service, deps=None, agents={}, trace_sink=traces.append
        )

        result = await next(
            tool for tool in tools if tool.__name__ == "valuation_analysis"
        )("AAPL")

        self.assertEqual(result["capability"], "valuation_analysis")
        self.assertEqual(traces[0].tool_name, "valuation_analysis")
        self.assertEqual(traces[0].status, "success")
        self.assertEqual(traces[0].metadata["artifact_id"], "art_test")


if __name__ == "__main__":
    unittest.main()
