"""Check all financial methods through the same business execution boundary."""

import unittest
from contextlib import asynccontextmanager

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import register_financial_capabilities
from agentic_rag.capabilities.finrobot import (
    FINROBOT_CAPABILITIES,
    FinRobotCapabilityService,
)
from agentic_rag.contracts import Principal
from agentic_rag.providers.finrobot import FinRobotResources
from agentic_rag.providers.model import ModelConnection


class FinancialExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_financial_entry_point_and_named_methods_share_real_adapter(self):
        calls = []
        contexts = []
        closed = []

        class PipelineResult:
            artifact_id = None

            def __init__(self):
                self.structured_data = {"value": 10}

            def format_summary(self):
                return "Native pipeline output"

            def collect_warnings(self):
                return ["Data provider fallback"]

        class Runner:
            async def run(self, key, *, ticker, deps, agents):
                calls.append((key, ticker, deps, agents))
                return PipelineResult()

        @asynccontextmanager
        async def resources(context):
            contexts.append(context)
            try:
                yield FinRobotResources("deps", {"analysis": "agent"})
            finally:
                closed.append(context.run_id)

        executor = CapabilityExecutor(
            register_financial_capabilities(
                FinRobotCapabilityService(Runner()), resources
            )
        )
        principal = Principal("tenant-a", "user-a")
        for definition in FINROBOT_CAPABILITIES:
            for name, arguments in (
                ("financial_analysis", {"ticker": "aapl", "analysis": definition.name}),
                (definition.name, {"ticker": "aapl"}),
            ):
                result = await executor.execute(name, arguments, principal)
                self.assertEqual(calls[-1][:2], (definition.pipeline_key, "AAPL"))
                self.assertEqual(contexts[-1].principal, principal)
                self.assertEqual(result.output.status, "partial")
                self.assertEqual(result.output.structured_data["data"]["value"], 10)
                self.assertIn(result.run_id, closed)
        with self.assertRaises(CapabilityError):
            await executor.execute(
                "financial_analysis",
                {"ticker": "AAPL", "analysis": "unsupported"},
                principal,
            )

    def test_api_model_settings_are_replaceable_and_do_not_print_secrets(self):
        for base_url in ("https://api.deepseek.com", "http://internal-model:8000/v1"):
            connection = ModelConnection(base_url, "custom-model", "private-key")
            self.assertNotIn("private-key", repr(connection))
        for base_url in (
            "file:///model",
            "https://secret@example.com",
            "https://example.com?key=secret",
        ):
            with self.assertRaises(ValueError):
                ModelConnection(base_url, "model", "private-key")

    def test_provider_options_cannot_override_identity_tools_or_limits(self):
        options = {"thinking": {"type": "disabled"}}
        connection = ModelConnection(
            "https://api.example", "model", "private-key", options
        )
        options["thinking"]["type"] = "enabled"
        self.assertEqual(connection.extra_body["thinking"]["type"], "disabled")
        for key in (
            "api_key",
            "messages",
            "tools",
            "tool_choice",
            "max_tokens",
            "base_url",
        ):
            with self.assertRaises(ValueError):
                ModelConnection(
                    "https://api.example", "model", "key", {key: "override"}
                )


if __name__ == "__main__":
    unittest.main()
