"""Deterministic CNY statement analysis with same-period comparisons."""

import math
from datetime import date

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.financial_data.china import ChinaStatement


def analyze_china_statements(
    statements: dict[str, dict[date, ChinaStatement]], requested: date | None = None
) -> tuple[date, dict, tuple[str, ...]]:
    """Analyze matching consolidated periods without inventing quarterly/TTM data.

    Ratios are decimals. Growth compares the same year-to-date or annual window;
    nonpositive growth bases and zero denominators produce None. Three-year
    revenue CAGR reuses FinRobot's pure operator. No model, FX conversion or
    implicit US valuation assumptions are involved.
    """

    common = set.intersection(
        *(set(statements[kind]) for kind in ("income", "balance", "cashflow"))
    )
    if not common or (requested is not None and requested not in common):
        raise CapabilityError(
            "data_unavailable",
            "No matching consolidated financial report period is available",
        )
    period = requested or max(common)
    income = statements["income"][period].values
    balance = statements["balance"][period].values
    cashflow = statements["cashflow"][period].values
    warnings = []
    if requested is None and any(
        max(periods) > period for periods in statements.values() if periods
    ):
        warnings.append(
            f"Latest statement periods differ; analysis uses their common period {period.isoformat()}."
        )
    required = (
        income.get("revenue"),
        income.get("net_profit"),
        balance.get("total_assets"),
        balance.get("total_liabilities"),
        cashflow.get("operating_cash_flow"),
    )
    if any(value is None for value in required):
        warnings.append(
            "One or more required financial statement amounts are unavailable."
        )

    def divide(numerator, denominator):
        if numerator is None or denominator is None or denominator <= 0:
            return None
        value = numerator / denominator
        return value if math.isfinite(value) else None

    previous = statements["income"].get(period.replace(year=period.year - 1))
    previous_values = previous.values if previous else {}

    def growth(field):
        current, base = income.get(field), previous_values.get(field)
        ratio = divide(current, base)
        return ratio - 1 if ratio is not None else None

    revenue, cost = income.get("revenue"), income.get("cost_of_revenue")
    gross_profit = revenue - cost if revenue is not None and cost is not None else None
    cfo, capex = (
        cashflow.get("operating_cash_flow"),
        cashflow.get("capital_expenditure"),
    )
    start = statements["income"].get(period.replace(year=period.year - 3))
    revenue_cagr = None
    if (
        start is not None
        and start.values.get("revenue") is not None
        and revenue is not None
    ):
        from finrobot.engine.compute.operators.data_processor import calculate_cagr

        revenue_cagr = calculate_cagr(start.values["revenue"], revenue, 3)
    if previous is None:
        warnings.append(
            "The same-period prior-year income statement is unavailable; year-on-year growth is withheld."
        )
    metrics = {
        "revenue_growth_yoy": growth("revenue"),
        "net_profit_growth_yoy": growth("net_profit"),
        "gross_margin": divide(gross_profit, revenue),
        "net_margin": divide(income.get("net_profit"), revenue),
        "liabilities_to_assets": divide(
            balance.get("total_liabilities"), balance.get("total_assets")
        ),
        "current_ratio": divide(
            balance.get("current_assets"), balance.get("current_liabilities")
        ),
        "operating_cash_to_net_profit": divide(cfo, income.get("net_profit")),
        "operating_cash_after_capex": cfo - capex
        if cfo is not None and capex is not None
        else None,
        "revenue_cagr_3y_same_period": revenue_cagr,
    }
    return period, metrics, tuple(warnings)
