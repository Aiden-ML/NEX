"""Normalize dated mainland prices, disclosed share counts and treasury rates."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.financial_data.china import ChinaSecurity, number
from agentic_rag.providers.china_finance import ChinaMarketBatch


@dataclass(frozen=True, slots=True)
class ChinaMarketSnapshot:
    """Dated inputs in CNY/share, shares and decimal rate; no valuation assumptions.

    Share capital is the latest effective and announced record known by the
    closing-price date. Historical requests do not establish a point-in-time
    archive: the vendor can still revise an old record. Undated capital records
    are excluded. Raw selected rows stay
    available for evidence generation. The close is unadjusted, not a live tick.
    """

    ticker: str
    requested_date: date
    price_date: date
    closing_price_cny: float
    capital_effective_date: date
    capital_announcement_date: date
    shares_outstanding: int
    treasury_date: date
    treasury_10y_rate: float
    fetched_at: datetime
    source_rows: dict[str, dict[str, Any]]


def _day(value: Any) -> date:
    try:
        return datetime.fromisoformat(str(value)).date()
    except (ValueError, TypeError):
        raise CapabilityError(
            "invalid_response", "Invalid market source date"
        ) from None


def _positive(value: Any) -> float:
    result = number(value)
    if result is None or result <= 0:
        raise CapabilityError(
            "invalid_response", "A positive source amount is required"
        )
    return result


def _shares(value: Any) -> int:
    """Convert CNINFO's ten-thousand-share unit exactly, without rounding shares."""

    _positive(value)
    converted = Decimal(str(value).replace(",", "")) * 10_000
    if converted != converted.to_integral_value() or converted > 2**63 - 1:
        raise CapabilityError("invalid_response", "Invalid disclosed share count")
    return int(converted)


def _latest(rows, key, value) -> dict:
    """Reject ambiguous values at the latest eligible date instead of choosing one."""

    if not rows:
        raise CapabilityError(
            "data_unavailable", "No matching market source is available"
        )
    latest = max(key(row) for row in rows)
    matches = [row for row in rows if key(row) == latest]
    if len({value(row) for row in matches}) != 1:
        raise CapabilityError("invalid_response", "Conflicting market source values")
    return matches[0]


def normalize_china_market(
    ticker: str, batch: ChinaMarketBatch, as_of: date
) -> ChinaMarketSnapshot:
    """Select recent unadjusted close and inputs known by that close's date.

    Uses only the exact China treasury curve, not corporate/AAA yields. The
    source's percentage yield becomes a decimal; CNINFO capital in ten thousand
    shares becomes whole shares. Missing, stale, future-only, conflicting or
    nonfinite inputs raise sanitized CapabilityError; no vendor fallback occurs.
    """

    security = ChinaSecurity.parse(ticker)
    if any(
        not isinstance(batch.rows.get(kind), list)
        for kind in ("quotes", "capital", "yields")
    ):
        raise CapabilityError(
            "invalid_response", "Incomplete China market source batch"
        )
    quotes = [row for row in batch.rows["quotes"] if _day(row.get("date")) <= as_of]
    quote = _latest(
        quotes, lambda row: _day(row["date"]), lambda row: _positive(row.get("close"))
    )
    price_date = _day(quote["date"])
    if price_date < as_of - timedelta(days=14):
        raise CapabilityError(
            "data_unavailable", "Closing price is outside the requested window"
        )
    capital = [
        row
        for row in batch.rows["capital"]
        if row.get("证券代码") == security.code
        and row.get("变动日期") is not None
        and row.get("公告日期") is not None
        and _day(row.get("变动日期")) <= price_date
        and _day(row.get("公告日期")) <= price_date
    ]
    capital_row = _latest(
        capital,
        lambda row: (_day(row["变动日期"]), _day(row["公告日期"])),
        lambda row: _shares(row.get("总股本")),
    )
    yields = [
        row
        for row in batch.rows["yields"]
        if row.get("曲线名称") == "中债国债收益率曲线"
        and _day(row.get("日期")) <= price_date
    ]
    yield_row = _latest(
        yields, lambda row: _day(row["日期"]), lambda row: number(row.get("10年"))
    )
    treasury_date = _day(yield_row["日期"])
    rate = number(yield_row.get("10年"))
    if rate is None or not 0 <= rate <= 100:
        raise CapabilityError("invalid_response", "Invalid China treasury yield")
    if treasury_date < price_date - timedelta(days=14):
        raise CapabilityError("data_unavailable", "China treasury yield is stale")
    return ChinaMarketSnapshot(
        security.ticker,
        as_of,
        price_date,
        _positive(quote["close"]),
        _day(capital_row["变动日期"]),
        _day(capital_row["公告日期"]),
        _shares(capital_row["总股本"]),
        treasury_date,
        rate / 100,
        batch.fetched_at,
        {
            "quote": dict(quote),
            "capital": dict(capital_row),
            "treasury": dict(yield_row),
        },
    )
