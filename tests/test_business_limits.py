"""Verify configured deadlines reach the composed capability execution boundary."""

import asyncio
import os
import unittest
from unittest.mock import patch

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.contracts import Principal
from agentic_rag.runtime.business import build_business_runtime
from agentic_rag.runtime.business_limits import BusinessLimits


class BusinessLimitsTests(unittest.IsolatedAsyncioTestCase):
    def environment(self, **overrides):
        """Keep system settings while isolating business deployment values."""

        return {
            **{k: v for k, v in os.environ.items() if not k.startswith("AGENTIC_RAG_")},
            **overrides,
        }

    async def test_configured_deadline_cancels_real_composed_handler(self):
        environment = self.environment(
            AGENTIC_RAG_CAPABILITY_TIMEOUT_SECONDS="0.01",
            AGENTIC_RAG_CHINA_FINANCE_URL="https://example.test",
        )
        with patch.dict(os.environ, environment, clear=True):
            runtime = build_business_runtime()
        cancelled = []

        async def slow_source(symbol):
            try:
                await asyncio.sleep(1)
            finally:
                cancelled.append(symbol)

        # Replace only the network port, leaving registration and execution intact.
        with (
            patch.object(runtime.china_finance._source, "statements", slow_source),
            self.assertRaises(CapabilityError) as error,
        ):
            await runtime.executor.execute(
                "financial_analysis", {"ticker": "600519"}, Principal("t", "u")
            )
        self.assertEqual(error.exception.code, "timeout")
        self.assertEqual(error.exception.trace.status, "timeout")
        self.assertEqual(cancelled, ["sh600519"])
        await runtime.close()

    async def test_deadlines_validate_without_echoing_values(self):
        for value in ("0", "-1", "nan", "inf", "private-value", ""):
            with (
                patch.dict(
                    os.environ,
                    self.environment(AGENTIC_RAG_AGENT_TIMEOUT_SECONDS=value),
                    clear=True,
                ),
                self.assertRaises(ValueError) as error,
            ):
                BusinessLimits.from_env()
            self.assertEqual(
                str(error.exception),
                "AGENTIC_RAG_AGENT_TIMEOUT_SECONDS must be finite positive seconds",
            )
        with patch.dict(os.environ, self.environment(), clear=True):
            self.assertEqual(BusinessLimits.from_env(), BusinessLimits())
