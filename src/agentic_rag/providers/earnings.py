"""Optional native earnings fallback and observed-data step integration.

Loaded only inside native financial execution. Yahoo EPS is normalized/non-GAAP,
with fiscal-period dates and no historical revenue consensus. This adapter keeps
those limits explicit while reusing FinRobot's surprise calculations and pipeline.
"""

import asyncio
import math
from datetime import UTC, date, datetime
from typing import Any

from finrobot.engine.compute.operators.earnings import calculate_earnings_surprises
from finrobot.engine.data.interface import (
    DataProvider,
    DataResult,
    ProviderError,
    RateLimitedProviderError,
)
from finrobot.engine.data.ticker import validate_ticker
from finrobot.engine.data.types import DataType
from finrobot.engine.models.financial import EarningsResult, StepOutput
from finrobot.engine.pipelines.base import StructuredValidator
from finrobot.engine.pipelines.validators import ValidationResult
from pydantic import Field


def normalize_yahoo_earnings(rows: list[dict], *, today: date) -> list[dict]:
    """Read up to 40 distinct fiscal periods; reject conflicts and mixed caliber.

    Missing/nonfinite actual or estimate pairs are excluded, genuine zeros remain.
    Revenue is explicitly unavailable. Future and invalid periods are excluded;
    duplicate conflicting periods and unexpected methodology raise ValueError.
    Returned records are most recent first, as the native streak operator needs.
    """

    if len(rows) > 40:
        raise ValueError("Earnings response exceeds the supported history size")
    periods = {}
    for row in rows:
        try:
            period = date.fromisoformat(str(row["quarter"])[:10])
        except (KeyError, ValueError):
            continue
        if period > today or period.year < 1900:
            continue
        if row.get("methodology") != "normalized":
            raise ValueError("Expected normalized EPS methodology")
        pair = (row.get("epsActual"), row.get("epsEstimate"))
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in pair
        ):
            continue
        item = {
            "date": period.isoformat(),
            "eps_actual": float(pair[0]),
            "eps_estimated": float(pair[1]),
            "revenue_actual": None,
            "revenue_estimated": None,
        }
        if period in periods and periods[period] != item:
            raise ValueError("Conflicting earnings records for one fiscal period")
        periods[period] = item
    return [periods[key] for key in sorted(periods, reverse=True)]


def _read_yahoo_history(ticker: str) -> list[dict]:
    import yfinance as yf

    frame = yf.Ticker(ticker).get_earnings_history(methodology="normalized")
    return frame.reset_index().to_dict(orient="records")


class YahooEarningsProvider(DataProvider):
    """EARNINGS-only fallback after native providers; no API key or local model.

    Uses yfinance's HTTP client and its request timeouts in a worker thread. Task
    cancellation cannot stop an in-flight SDK thread. No application-level retry
    is added. Only bare US symbols are accepted; listing existence is not inferred.
    """

    @property
    def name(self) -> str:
        return "platform_yahoo_earnings"

    def capabilities(self) -> list[DataType]:
        return [DataType.EARNINGS]

    async def fetch(
        self, ticker: str, data_type: str | DataType, **kwargs: Any
    ) -> DataResult:
        """Return observed normalized EPS; provider errors contain no raw payload."""

        from yfinance.exceptions import YFRateLimitError

        symbol = validate_ticker(ticker)
        if data_type != DataType.EARNINGS or "." in symbol or not symbol[0].isalpha():
            raise ProviderError("Yahoo EPS fallback supports US earnings only")
        try:
            rows = await asyncio.to_thread(_read_yahoo_history, symbol)
            history = normalize_yahoo_earnings(rows, today=datetime.now(UTC).date())
        except YFRateLimitError:
            raise RateLimitedProviderError("Yahoo EPS source is rate limited") from None
        except Exception as exc:
            raise ProviderError("Yahoo EPS source is unavailable") from exc
        if not history:
            raise ProviderError("Yahoo EPS source has no observed history")
        return DataResult(
            data={
                "earnings_history": history,
                "eps_methodology": "normalized_non_gaap",
                "date_basis": "fiscal_period_end",
            },
            provider=self.name,
            ticker=symbol,
            data_type=DataType.EARNINGS,
            timestamp=datetime.now(UTC),
            warnings=[
                "Yahoo normalized/non-GAAP EPS; dates are fiscal period ends, not release dates.",
                "Historical revenue consensus is unavailable from the Yahoo EPS source.",
            ],
        )


class ObservedEarningsResult(EarningsResult):
    """Native metrics plus source coverage; undefined aggregates stay missing."""

    beat_rate: float | None = Field(default=None, ge=0, le=1)
    avg_eps_surprise_pct: float | None = None
    avg_revenue_surprise_pct: float | None = None
    consecutive_beats: int | None = Field(default=None, ge=0)
    data_source: str | None = None
    timestamp: str | None = None
    eps_methodology: str | None = None
    date_basis: str | None = None
    warnings: list[str] = Field(default_factory=list)


async def execute_observed_earnings(
    agent: Any,
    deps: Any,
    prompt: str,
    structured_context: dict,
    ticker: str,
    **kwargs: Any,
) -> StepOutput:
    """Reuse native math with source provenance and no zero placeholders.

    This replaces only the first deterministic step in the request-owned native
    earnings pipeline. Subsequent context, analysis, outlook and artifact steps
    remain native. Missing provider data is a partial observation, not invented
    quarters. Warnings reach both subsequent model context and platform output.
    """

    warnings = []
    source = None
    try:
        source = await deps.data_layer.fetch(DataType.EARNINGS, ticker)
        history = source.data.get("earnings_history", [])
        warnings.extend(source.warnings)
    except (ProviderError, ValueError, KeyError):
        history = []
        warnings.append("Earnings source is unavailable; no observed quarters.")
    calculated = calculate_earnings_surprises(ticker, history)
    values = calculated.model_dump()
    if not any(row.eps_surprise_pct is not None for row in calculated.surprises):
        values.update(beat_rate=None, avg_eps_surprise_pct=None, consecutive_beats=None)
        warnings.append(
            "No defined EPS surprise samples; EPS aggregates are unavailable."
        )
    if not any(row.revenue_surprise_pct is not None for row in calculated.surprises):
        values["avg_revenue_surprise_pct"] = None
        warnings.append(
            "No defined revenue surprise samples; revenue aggregate is unavailable."
        )
    observed = ObservedEarningsResult(
        **values,
        data_source=source.provider if source else None,
        timestamp=source.timestamp.isoformat() if source else None,
        eps_methodology=source.data.get("eps_methodology") if source else None,
        date_basis=source.data.get("date_basis") if source else None,
        warnings=list(dict.fromkeys(warnings)),
    )
    return StepOutput(
        text=observed.model_dump_json(), structured=observed, warnings=observed.warnings
    )


def configure_earnings_pipeline(pipeline: Any) -> None:
    """Attach the observed-data boundary to a fresh native pipeline, in place.

    Reject an unexpected upstream layout rather than replacing an unrelated step.
    Never mutates registry factories, shared classes or upstream source files.
    """

    if not pipeline.steps or pipeline.steps[0].name != "earnings_data":
        raise ValueError("Unsupported native earnings pipeline layout")

    def validate_observed(result: ObservedEarningsResult) -> ValidationResult:
        return ValidationResult(passed=isinstance(result, ObservedEarningsResult))

    pipeline.steps[0].executor = execute_observed_earnings
    pipeline.steps[0].validator = StructuredValidator(
        validate_observed, lambda text: ValidationResult(passed=False)
    )
