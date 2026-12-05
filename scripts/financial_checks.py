"""Observable output checks for native finance smoke tests, not investment scoring."""

import math
from collections.abc import Mapping
from typing import Any


def check_financial_output(capability: str, data: Mapping[str, Any]) -> dict[str, bool]:
    """Check native output contracts, preserving legitimate zero/negative returns."""

    def finite(value: Any) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )

    def fields(step: str, names: tuple[str, ...]) -> dict[str, bool]:
        output = data.get(step)
        return {
            f"{step}.{name}": isinstance(output, Mapping) and finite(output.get(name))
            for name in names
        }

    if capability == "valuation_analysis":
        return fields(
            "dcf_calc", ("wacc", "implied_price", "enterprise_value", "equity_value")
        )
    if capability == "dividend_valuation":
        return fields(
            "ddm_calc",
            ("cost_of_equity", "equity_value_per_share", "pv_dividends_total"),
        )
    if capability == "buyout_analysis":
        return fields("lbo_calculation", ("irr", "moic", "entry_ev", "exit_ev"))
    if capability == "earnings_analysis":
        earnings = data.get("earnings_data")
        return {
            "observed_earnings_quarters": isinstance(earnings, Mapping)
            and bool(earnings.get("surprises"))
        }
    if capability == "peer_comparison":
        peers = data.get("statistical_bench")
        return {
            "observed_peers": isinstance(peers, Mapping) and bool(peers.get("peers"))
        }
    if capability == "equity_research_report":
        return {
            "financial_snapshot": bool(data.get("data_collection")),
            "investment_thesis": bool(data.get("thesis")),
        }
    if capability == "investment_committee_memo":
        financials = data.get("financial_analysis")
        return {
            name: isinstance(financials, Mapping) and bool(financials.get(name))
            for name in ("financial_data", "dcf_result", "lbo_result")
        }
    raise ValueError("No output checks exist for this financial capability")
