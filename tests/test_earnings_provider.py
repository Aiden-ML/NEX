"""Check observed EPS coverage, native math and the fallback registration boundary."""

import json
import unittest
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from finrobot.engine.data.cache import DataCache
from finrobot.engine.data.interface import (
    DataResult,
    ProviderError,
    RateLimitedProviderError,
)
from finrobot.engine.data.layer import DataLayer
from finrobot.engine.data.types import DataType
from finrobot.engine.pipelines.earnings_analysis import (
    create_earnings_analysis_pipeline,
)
from yfinance.exceptions import YFRateLimitError

from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import register_financial_capabilities
from agentic_rag.capabilities.finrobot import FinRobotCapabilityService
from agentic_rag.contracts import Principal
from agentic_rag.providers.earnings import (
    YahooEarningsProvider,
    configure_earnings_pipeline,
    execute_observed_earnings,
    normalize_yahoo_earnings,
)
from agentic_rag.providers.finrobot import FinRobotResources


def source(history, **metadata):
    return DataResult(
        data={"earnings_history": history, **metadata},
        provider="fixture",
        ticker="KO",
        data_type=DataType.EARNINGS,
        timestamp=datetime(2026, 11, 27, tzinfo=UTC),
    )


class EarningsProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_chain_falls_back_on_failure_and_preserves_empty_primary(self):
        class Primary:
            name = "fixture_primary"

            def capabilities(self):
                return [DataType.EARNINGS]

            async def fetch(self, ticker, data_type, **kwargs):
                if self.is_empty:
                    return source([])
                raise ProviderError("Primary unavailable")

        rows = [
            {
                "quarter": "2025-12-31",
                "epsActual": 1,
                "epsEstimate": 0.8,
                "methodology": "normalized",
            }
        ]
        for empty in (False, True):
            with TemporaryDirectory() as directory:
                primary = Primary()
                primary.is_empty = empty
                layer = DataLayer(
                    [primary], DataCache(str(Path(directory) / "cache.db"))
                )
                layer.add_providers([YahooEarningsProvider()])
                try:
                    with patch(
                        "agentic_rag.providers.earnings._read_yahoo_history",
                        return_value=rows,
                    ) as read:
                        result = await layer.fetch(DataType.EARNINGS, "KO")
                        self.assertEqual(
                            bool(result.data["earnings_history"]), not empty
                        )
                        self.assertEqual(read.call_count, 0 if empty else 1)
                finally:
                    await layer.close()

    def test_period_sorting_missing_values_zero_and_conflicts(self):
        def row(period, actual=1.0, estimated=1.0, **extra):
            return {
                "quarter": period,
                "epsActual": actual,
                "epsEstimate": estimated,
                "methodology": "normalized",
                **extra,
            }

        rows = [
            row("2026-03-31"),
            row("2026-09-30", 0.0, 0.0),
            row("2026-06-30", -0.5, -0.6),
            row("2026-06-30", -0.5, -0.6),
            row("2026-12-31"),
            row("2025-12-31", None),
            row("2025-09-30", float("nan")),
            row("2025-06-30", True),
        ]
        normalized = normalize_yahoo_earnings(rows, today=date(2026, 11, 27))
        self.assertEqual(
            [item["date"] for item in normalized],
            ["2026-09-30", "2026-06-30", "2026-03-31"],
        )
        self.assertEqual(normalized[0]["eps_actual"], 0.0)
        self.assertEqual(normalized[0]["eps_estimated"], 0.0)
        self.assertTrue(all(item["revenue_estimated"] is None for item in normalized))
        for invalid in (
            [row("2026-03-31"), row("2026-03-31", 2.0)],
            [row("2026-03-31", methodology="gaap")],
            rows * 6,
        ):
            with self.assertRaises(ValueError):
                normalize_yahoo_earnings(invalid, today=date(2026, 11, 27))

    async def test_provider_is_eps_only_bounded_and_errors_do_not_expose_payload(self):
        provider = YahooEarningsProvider()
        self.assertEqual(provider.capabilities(), [DataType.EARNINGS])
        rows = [
            {
                "quarter": "2025-12-31",
                "epsActual": 1,
                "epsEstimate": 0.8,
                "methodology": "normalized",
            }
        ]
        with patch(
            "agentic_rag.providers.earnings._read_yahoo_history", return_value=rows
        ) as read:
            result = await provider.fetch("ko", DataType.EARNINGS)
            read.assert_called_once_with("KO")
            self.assertEqual(result.data["eps_methodology"], "normalized_non_gaap")
            self.assertEqual(result.data["date_basis"], "fiscal_period_end")
            for ticker, kind in (
                ("0700.HK", DataType.EARNINGS),
                ("KO", DataType.PRICE),
            ):
                with self.assertRaises(ProviderError):
                    await provider.fetch(ticker, kind)
            self.assertEqual(read.call_count, 1)
        for error, expected in (
            (YFRateLimitError(), RateLimitedProviderError),
            (RuntimeError("private-provider-payload"), ProviderError),
        ):
            with patch(
                "agentic_rag.providers.earnings._read_yahoo_history", side_effect=error
            ) as read:
                with self.assertRaises(expected) as caught:
                    await provider.fetch("KO", DataType.EARNINGS)
                self.assertNotIn("private-provider-payload", str(caught.exception))
                self.assertEqual(read.call_count, 1)

    async def test_eps_only_reuses_native_math_and_keeps_missing_revenue_null(self):
        history = [
            {"date": "2026-09-30", "eps_actual": 0.9, "eps_estimated": 0.8},
            {"date": "2026-06-30", "eps_actual": 0.8, "eps_estimated": 0.8},
        ]
        result = source(
            history,
            eps_methodology="normalized_non_gaap",
            date_basis="fiscal_period_end",
        )
        deps = SimpleNamespace(
            data_layer=SimpleNamespace(fetch=AsyncMock(return_value=result))
        )
        step = await execute_observed_earnings(None, deps, "", {}, "KO")
        data = step.structured.model_dump()
        self.assertEqual(data["beat_rate"], 0.5)
        self.assertAlmostEqual(data["avg_eps_surprise_pct"], 6.25)
        self.assertEqual(data["consecutive_beats"], 1)
        self.assertIsNone(data["avg_revenue_surprise_pct"])
        self.assertEqual(data["eps_methodology"], "normalized_non_gaap")
        self.assertIsNone(json.loads(step.text)["avg_revenue_surprise_pct"])
        self.assertEqual(step.warnings, data["warnings"])

    async def test_real_zero_is_preserved_and_undefined_zero_estimate_is_not_measured(
        self,
    ):
        for history, expected_rate, expected_eps, expected_revenue in (
            (
                [{"date": "2026-09-30", "eps_actual": 0, "eps_estimated": 0}],
                None,
                None,
                None,
            ),
            (
                [
                    {
                        "date": "2026-09-30",
                        "eps_actual": 1,
                        "eps_estimated": 1,
                        "revenue_actual": 100,
                        "revenue_estimated": 100,
                    }
                ],
                0.0,
                0.0,
                0.0,
            ),
            ([], None, None, None),
        ):
            deps = SimpleNamespace(
                data_layer=SimpleNamespace(
                    fetch=AsyncMock(return_value=source(history))
                )
            )
            step = await execute_observed_earnings(None, deps, "", {}, "KO")
            self.assertEqual(step.structured.beat_rate, expected_rate)
            self.assertEqual(step.structured.avg_eps_surprise_pct, expected_eps)
            self.assertEqual(step.structured.avg_revenue_surprise_pct, expected_revenue)

    async def test_provider_unavailable_has_no_fabricated_samples(self):
        deps = SimpleNamespace(
            data_layer=SimpleNamespace(
                fetch=AsyncMock(side_effect=ProviderError("private"))
            )
        )
        step = await execute_observed_earnings(None, deps, "", {}, "KO")
        self.assertEqual(step.structured.surprises, [])
        self.assertIsNone(step.structured.beat_rate)
        self.assertNotIn("private", step.text)

    async def test_native_runner_keeps_other_steps_and_platform_partial_evidence(self):
        pipeline = create_earnings_analysis_pipeline(
            {"data": None, "analysis": None, "synthesis": None}
        )
        other_steps = list(pipeline.steps[1:])
        configure_earnings_pipeline(pipeline)
        self.assertEqual(pipeline.steps[1:], other_steps)
        pipeline.steps = pipeline.steps[:1]
        pipeline.artifact_builder = None
        history = [{"date": "2026-09-30", "eps_actual": 1.1, "eps_estimated": 1.0}]
        deps = SimpleNamespace(
            data_layer=SimpleNamespace(
                fetch=AsyncMock(
                    return_value=source(history, eps_methodology="normalized_non_gaap")
                )
            ),
            settings=SimpleNamespace(),
            skill_runtime=None,
            artifact_store=None,
        )

        @asynccontextmanager
        async def resources(context):
            yield FinRobotResources(deps, {})

        executor = CapabilityExecutor(
            register_financial_capabilities(FinRobotCapabilityService(), resources)
        )
        with patch(
            "finrobot.engine.pipelines.registry.get_pipeline_spec",
            return_value=SimpleNamespace(factory=lambda agents: pipeline),
        ):
            execution = await executor.execute(
                "earnings_analysis", {"ticker": "KO"}, Principal("t", "u")
            )
        self.assertEqual(execution.output.status, "partial")
        self.assertEqual(execution.trace.status, "partial")
        evidence = execution.output.evidence[0]
        snapshot = json.loads(evidence.content)["selected_result_fields"]
        self.assertIsNone(snapshot["avg_revenue_surprise_pct"])
        self.assertEqual(snapshot["observed_quarters"], 1)
        self.assertEqual(snapshot["eps_methodology"], "normalized_non_gaap")
        self.assertEqual(evidence.metadata["status"], "partial")
        with self.assertRaises(ValueError):
            configure_earnings_pipeline(SimpleNamespace(steps=[]))
