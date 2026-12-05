"""Normalize mainland A-share identity and consolidated statement periods."""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from agentic_rag.capabilities.contracts import CapabilityError

FIELDS = {
    "income": {
        "revenue": "营业收入",
        "total_revenue": "营业总收入",
        "cost_of_revenue": "营业成本",
        "operating_profit": "营业利润",
        "net_profit": "净利润",
        "parent_net_profit": "归属于母公司所有者的净利润",
        "rd_expense": "研发费用",
        "eps_basic": "基本每股收益",
    },
    "balance": {
        "total_assets": "资产总计",
        "total_liabilities": "负债合计",
        "current_assets": "流动资产合计",
        "current_liabilities": "流动负债合计",
    },
    "cashflow": {
        "operating_cash_flow": "经营活动产生的现金流量净额",
        "capital_expenditure": "购建固定资产、无形资产和其他长期资产所支付的现金",
    },
}


@dataclass(frozen=True, slots=True)
class ChinaSecurity:
    """A validated mainland A-share code, never a company name or an ADR alias."""

    code: str
    exchange: str

    @classmethod
    def parse(cls, value: str) -> "ChinaSecurity":
        """Accept 600519, SH600519, 600519.SH or Yahoo's 600519.SS form.

        Exchange/code mismatches, B shares and ambiguous foreign codes fail
        before network access. Mainland HK and US listings are separate assets.
        """

        symbol = value.strip().upper()
        match = re.fullmatch(r"(?:(SH|SZ|BJ))?(\d{6})(?:\.(SH|SS|SZ|BJ))?", symbol)
        if not match:
            raise CapabilityError(
                "invalid_input", "A mainland A-share security code is required"
            )
        prefix, code, suffix = match.groups()
        inferred = (
            "SH"
            if code.startswith("6")
            else "SZ"
            if code.startswith(("0", "3"))
            else "BJ"
            if code.startswith(("4", "8", "92"))
            else None
        )
        suffix = "SH" if suffix == "SS" else suffix
        if inferred is None or any(
            item and item != inferred for item in (prefix, suffix)
        ):
            raise CapabilityError(
                "invalid_input", "Security code and exchange do not match"
            )
        return cls(code, inferred)

    @property
    def ticker(self) -> str:
        """Return the platform's exchange-qualified code, preserving leading zeros."""

        return f"{self.code}.{self.exchange}"

    @property
    def sina_symbol(self) -> str:
        """Return the upstream market prefix used by the Sina statements API."""

        return f"{self.exchange.lower()}{self.code}"


def number(value: Any) -> float | None:
    """Preserve missing/nonfinite values as None; zero is a valid observation."""

    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value.replace(",", "") if isinstance(value, str) else value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def report_date(value: Any) -> date:
    """Read the source's YYYYMMDD or ISO date; reject invalid report periods."""

    text = str(value).strip()
    try:
        result = date.fromisoformat(text[:10])
    except ValueError as exc:
        raise CapabilityError(
            "invalid_response", "Financial report date is invalid"
        ) from exc
    if result.year < 1900 or (result.month, result.day) not in (
        (3, 31),
        (6, 30),
        (9, 30),
        (12, 31),
    ):
        raise CapabilityError(
            "invalid_response", "Financial report is not a quarter end"
        )
    return result


@dataclass(frozen=True, slots=True)
class ChinaStatement:
    """One source row, with cumulative flows distinguished from balance stocks."""

    kind: str
    period_end: date
    currency: str
    period_basis: str
    values: Mapping[str, float | None]
    announcement_date: str | None
    updated_at: str | None
    source_row: Mapping[str, Any]


def normalize_statements(
    rows: Mapping[str, list[dict]],
) -> dict[str, dict[date, ChinaStatement]]:
    """Keep consolidated CNY statements and the latest reported revision per period.

    Values retain the Sina source's yuan scale (EPS is yuan/share); no currency
    conversion or cumulative-to-single-quarter arithmetic happens here. Missing
    or incompatible currencies/bases fail closed. A revision tie with conflicting
    financial values is rejected instead of silently selecting an arbitrary row.
    """

    result = {}
    for kind, fields in FIELDS.items():
        periods = {}
        for row in rows.get(kind, []):
            if "合并" not in str(row.get("类型", "")):
                continue
            if row.get("币种") != "CNY":
                raise CapabilityError(
                    "invalid_response", "Expected CNY consolidated statements"
                )
            period = report_date(row.get("报告日"))
            statement = ChinaStatement(
                kind,
                period,
                "CNY",
                "point_in_time"
                if kind == "balance"
                else "annual"
                if period.month == 12
                else "year_to_date",
                {name: number(row.get(field)) for name, field in fields.items()},
                str(row["公告日期"]) if row.get("公告日期") else None,
                str(row["更新日期"]) if row.get("更新日期") else None,
                dict(row),
            )
            previous = periods.get(period)
            revision = (statement.updated_at or "", statement.announcement_date or "")
            if previous:
                previous_revision = (
                    previous.updated_at or "",
                    previous.announcement_date or "",
                )
                if (
                    revision == previous_revision
                    and statement.values != previous.values
                ):
                    raise CapabilityError(
                        "invalid_response", "Conflicting financial statement revisions"
                    )
                if revision <= previous_revision:
                    continue
            periods[period] = statement
        result[kind] = periods
    return result
